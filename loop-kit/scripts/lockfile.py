#!/usr/bin/env python3
"""Exclusive tick locks and atomic JSON/text writes for the loop suite.

Standard library only, Windows and POSIX. A lock is created atomically from a
fully-written sibling temp file (via hard link, falling back to O_CREAT|O_EXCL),
so racing ticks never observe an empty or half-written lock file. Stale lock
takeover is serialized behind a short-lived takeover gate so two racers cannot
delete each other's newly created lock, and optional ownership tokens prevent a
slow process from releasing another holder's lock.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loop_common  # noqa: E402

LOCK_SUFFIX = ".lock"
DEFAULT_STALE_SECONDS = 7200
# Grace window for an unreadable lock file (e.g. a fallback writer mid-flush).
EMPTY_LOCK_GRACE_SECONDS = 5.0
# Short TTL for a crashed takeover-gate file.
TAKEOVER_GATE_STALE_SECONDS = 30.0

# Re-export canonical atomic I/O helpers from loop_common for backward compatibility.
read_json = loop_common.read_json_optional
write_json = loop_common.write_json
write_text = loop_common.write_text


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value: str) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def age_seconds(acquired_at: str, now: datetime | None = None) -> float | None:
    started = parse_iso(acquired_at)
    if started is None:
        return None
    return ((now or utc_now()) - started).total_seconds()


def _validate_stale_seconds(stale_seconds: int) -> None:
    if stale_seconds < 0:
        raise ValueError(f"stale_seconds must be >= 0 (got {stale_seconds})")


def lock_path(state_dir: Path, name: str) -> Path:
    try:
        safe = loop_common.sanitize_filename_token(name, label="lock name")
    except loop_common.LoopUsageError as exc:
        raise ValueError(str(exc)) from exc
    return Path(state_dir) / f"tick-{safe}{LOCK_SUFFIX}"


def _file_age(path: Path) -> float | None:
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    return max(0.0, time.time() - mtime)


def lock_state(state_dir: Path, name: str, stale_seconds: int = DEFAULT_STALE_SECONDS) -> dict:
    """Describe a lock without changing it."""
    _validate_stale_seconds(stale_seconds)
    path = lock_path(state_dir, name)
    payload = read_json(path)
    if not isinstance(payload, dict):
        # If the lock file exists but is unreadable/empty, guard very fresh files
        # so a racing process never unlinks a lock mid-write.
        file_age = _file_age(path)
        if file_age is None:
            return {
                "name": name,
                "path": str(path),
                "held": False,
                "stale": False,
                "payload": None,
                "ageSeconds": None,
            }
        stale = file_age > max(EMPTY_LOCK_GRACE_SECONDS, float(stale_seconds))
        return {
            "name": name,
            "path": str(path),
            "held": True,
            "stale": stale,
            "payload": None,
            "ageSeconds": file_age,
        }
    age = age_seconds(str(payload.get("acquiredAt", "")))
    if age is None:
        # Missing or malformed acquiredAt: fall back to file mtime so a corrupt
        # JSON lock cannot wedge forever.
        file_age = _file_age(path)
        if file_age is None:
            return {
                "name": name,
                "path": str(path),
                "held": False,
                "stale": False,
                "payload": None,
                "ageSeconds": None,
            }
        stale = file_age > max(EMPTY_LOCK_GRACE_SECONDS, float(stale_seconds))
        return {
            "name": name,
            "path": str(path),
            "held": True,
            "stale": stale,
            "payload": payload,
            "ageSeconds": file_age,
        }
    stale = age > stale_seconds
    return {
        "name": name,
        "path": str(path),
        "held": True,
        "stale": stale,
        "payload": payload,
        "ageSeconds": age,
    }


def _create_lock_atomically(path: Path, payload: dict) -> None:
    """Create ``path`` containing complete JSON, raising FileExistsError if present."""
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(tmp_name, path)
            return
        except FileExistsError:
            raise
        except OSError:
            # Filesystem without hard links: fall back to O_CREAT|O_EXCL single write.
            lock_fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(lock_fd, "wb") as lock_handle:
                lock_handle.write(encoded)
                lock_handle.flush()
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def _acquire_gate(gate_path: Path) -> bool:
    """Acquire a short-lived exclusive gate file for serializing stale lock takeover."""
    for _ in range(2):
        try:
            fd = os.open(str(gate_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"{os.getpid()}\n")
            return True
        except FileExistsError:
            age = _file_age(gate_path)
            if age is not None and age > TAKEOVER_GATE_STALE_SECONDS:
                try:
                    gate_path.unlink()
                    continue
                except OSError:
                    return False
            return False
        except OSError:
            return False
    return False


def _release_gate(gate_path: Path) -> None:
    try:
        gate_path.unlink()
    except OSError:
        pass


def acquire(state_dir: Path, name: str, stale_seconds: int = DEFAULT_STALE_SECONDS) -> dict:
    """Take the lock. Returns a dict with ``ok`` and, on refusal, ``reason``."""
    _validate_stale_seconds(stale_seconds)
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    path = lock_path(state_dir, name)
    token = secrets.token_hex(8)
    payload = {
        "name": name,
        "pid": os.getpid(),
        "host": socket.gethostname(),
        "acquiredAt": iso(utc_now()),
        "token": token,
    }
    try:
        _create_lock_atomically(path, payload)
        return {"ok": True, "path": str(path), "tookOver": False, "payload": payload, "token": token}
    except FileExistsError:
        current = lock_state(state_dir, name, stale_seconds)
        if current["held"] and not current["stale"]:
            return {"ok": False, "path": str(path), "reason": "held", "current": current}

        gate_path = state_dir / f"{path.name}.takeover"
        if not _acquire_gate(gate_path):
            return {
                "ok": False,
                "path": str(path),
                "reason": "held",
                "current": lock_state(state_dir, name, stale_seconds),
            }
        try:
            # Re-verify staleness inside the takeover gate so a second racer
            # can never delete a fresh lock created by the first winner.
            current = lock_state(state_dir, name, stale_seconds)
            if current["held"] and not current["stale"]:
                return {"ok": False, "path": str(path), "reason": "held", "current": current}
            took_over = current["payload"] or {}
            if current["held"]:
                tombstone = state_dir / f"{path.name}.stale.{os.getpid()}.{time.time_ns()}"
                try:
                    os.rename(path, tombstone)
                except OSError:
                    return {
                        "ok": False,
                        "path": str(path),
                        "reason": "held",
                        "current": lock_state(state_dir, name, stale_seconds),
                    }
                try:
                    tombstone.unlink()
                except OSError:
                    pass
            try:
                _create_lock_atomically(path, payload)
            except FileExistsError:
                return {
                    "ok": False,
                    "path": str(path),
                    "reason": "held",
                    "current": lock_state(state_dir, name, stale_seconds),
                }
            return {
                "ok": True,
                "path": str(path),
                "tookOver": bool(current["held"]),
                "previous": took_over,
                "previousAgeSeconds": current["ageSeconds"],
                "payload": payload,
                "token": token,
            }
        finally:
            _release_gate(gate_path)


def release(state_dir: Path, name: str, *, token: str | None = None) -> dict:
    """Release a lock. When ``token`` is provided, refuse to unlink another owner's lock."""
    state_dir = Path(state_dir)
    path = lock_path(state_dir, name)
    gate_path = state_dir / f"{path.name}.takeover"
    use_gate = token is not None and state_dir.is_dir()
    if use_gate and not _acquire_gate(gate_path):
        return {"ok": False, "path": str(path), "reason": "takeover in progress"}
    try:
        current = lock_state(state_dir, name)
        if token is not None:
            payload = current.get("payload")
            if not current["held"]:
                return {"ok": False, "path": str(path), "reason": "not held"}
            if not isinstance(payload, dict) or payload.get("token") != token:
                return {"ok": False, "path": str(path), "reason": "held by another owner"}
        try:
            path.unlink()
        except FileNotFoundError:
            return {"ok": False, "path": str(path), "reason": "not held"}
        except OSError as error:
            return {"ok": False, "path": str(path), "reason": f"unlink failed: {error}"}
        return {"ok": True, "path": str(path), "released": current["payload"]}
    finally:
        if use_gate:
            _release_gate(gate_path)
