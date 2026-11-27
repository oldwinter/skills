#!/usr/bin/env python3
"""Exclusive tick locks and atomic JSON writes for the loop suite.

Standard library only, Windows and POSIX. A lock is created atomically from a
fully-written sibling temp file (via hard link, falling back to O_CREAT|O_EXCL),
so racing ticks never observe an empty or half-written lock file. Stale lock
takeover renames the stale file to a unique tombstone first so two racers cannot
unlink each other's newly created lock.
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

LOCK_SUFFIX = ".lock"
DEFAULT_STALE_SECONDS = 7200
# Grace window for an unreadable lock file (e.g. a fallback writer mid-flush).
EMPTY_LOCK_GRACE_SECONDS = 5.0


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


def read_json(path: Path, default: object = None) -> object:
    """Read a JSON file using utf-8-sig so Windows BOM files still parse."""
    try:
        with path.open(encoding="utf-8-sig") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path: Path, payload: object) -> None:
    """Write JSON atomically: a sibling temp file, then ``os.replace``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=str(path.parent),
        prefix=path.name + ".",
        suffix=".tmp",
        delete=False,
    )
    try:
        with handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, path)
    except BaseException:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise


def write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=str(path.parent),
        prefix=path.name + ".",
        suffix=".tmp",
        delete=False,
        newline="\n",
    )
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, path)
    except BaseException:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise


def lock_path(state_dir: Path, name: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in name)
    return Path(state_dir) / f"tick-{safe}{LOCK_SUFFIX}"


def lock_state(state_dir: Path, name: str, stale_seconds: int = DEFAULT_STALE_SECONDS) -> dict:
    """Describe a lock without changing it."""
    path = lock_path(state_dir, name)
    payload = read_json(path)
    if not isinstance(payload, dict):
        # If the lock file exists but is unreadable/empty, guard very fresh files
        # so a racing process never unlinks a lock mid-write.
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return {
                "name": name,
                "path": str(path),
                "held": False,
                "stale": False,
                "payload": None,
                "ageSeconds": None,
            }
        file_age = max(0.0, time.time() - mtime)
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
    stale = age is not None and age > stale_seconds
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


def acquire(state_dir: Path, name: str, stale_seconds: int = DEFAULT_STALE_SECONDS) -> dict:
    """Take the lock. Returns a dict with ``ok`` and, on refusal, ``reason``."""
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    path = lock_path(state_dir, name)
    payload = {
        "name": name,
        "pid": os.getpid(),
        "host": socket.gethostname(),
        "acquiredAt": iso(utc_now()),
    }
    try:
        _create_lock_atomically(path, payload)
        return {"ok": True, "path": str(path), "tookOver": False, "payload": payload}
    except FileExistsError:
        current = lock_state(state_dir, name, stale_seconds)
        if current["held"] and not current["stale"]:
            return {"ok": False, "path": str(path), "reason": "held", "current": current}
        took_over = current["payload"] or {}
        # Rename the stale file to a unique tombstone so two racers cannot both
        # delete each other's fresh lock.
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
            "tookOver": True,
            "previous": took_over,
            "previousAgeSeconds": current["ageSeconds"],
            "payload": payload,
        }


def release(state_dir: Path, name: str) -> dict:
    path = lock_path(state_dir, name)
    current = lock_state(state_dir, name)
    try:
        path.unlink()
    except FileNotFoundError:
        return {"ok": False, "path": str(path), "reason": "not held"}
    except OSError as error:
        return {"ok": False, "path": str(path), "reason": f"unlink failed: {error}"}
    return {"ok": True, "path": str(path), "released": current["payload"]}
