"""Session file layout, process locking, event-sourced log replay, and canonical stop rules."""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from autoresearch_lib.common import (
    ARError,
    LockContentionError,
    SESSION,
    fmt,
    from_iso,
    iso,
    median,
    reached,
    utcnow,
)
from autoresearch_lib.git_ops import ensure_excluded, find_repo

EMPTY_LOCK_GRACE_SECONDS = 5.0
_WIN_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WIN_STILL_ACTIVE = 259


class Session:
    def __init__(self, repo: Path):
        self.repo = repo
        self.dir = repo / SESSION
        self.log = self.dir / "log.jsonl"
        self.program = self.dir / "program.md"
        self.ideas = self.dir / "ideas.md"
        self.logs = self.dir / "logs"
        self.patches = self.dir / "patches"
        self.hooks = self.dir / "hooks"
        self.relay = self.dir / "relay"
        self.stop_file = self.dir / "STOP"
        self.launcher = self.dir / "ar"
        self.pending_out = self.dir / "pending-trial.out"
        self.pending_pid = self.dir / "pending-trial.pid"
        self.pending_exit = self.dir / "pending-trial.exit"

    def rel(self, path: Path) -> str:
        try:
            return path.relative_to(self.repo).as_posix()
        except ValueError:
            return str(path)

    def read(self) -> List[Dict[str, Any]]:
        if not self.log.exists():
            return []
        entries = []
        for number, line in enumerate(self.log.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ARError(
                    f"{self.rel(self.log)}:{number} is not valid JSON ({exc}); repair or delete that line"
                ) from exc
            if not isinstance(parsed, dict):
                raise ARError(
                    f"{self.rel(self.log)}:{number} must be a JSON object; repair or delete that line"
                )
            entries.append(parsed)
        return entries

    def append(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        entry.setdefault("time", iso(utcnow()))
        self.dir.mkdir(parents=True, exist_ok=True)
        with self.log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry


def _win_pid_alive(pid: int) -> Optional[bool]:
    """Fast, exact Windows PID liveness check via kernel32 OpenProcess."""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            err = ctypes.get_last_error()
            # ERROR_ACCESS_DENIED (5) means the process exists under another privilege level.
            return err == 5
        try:
            exit_code = wintypes.DWORD()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return int(exit_code.value) == _WIN_STILL_ACTIVE
            return True
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return None


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        fast = _win_pid_alive(pid)
        if fast is not None:
            return fast
        # Fallback: tasklist CSV exact PID column match (binary stdout avoids OEM decode crash).
        try:
            proc = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        text = (proc.stdout or b"").decode("ascii", "ignore")
        for row in csv.reader(io.StringIO(text)):
            if len(row) >= 2 and row[1].strip() == str(pid):
                return True
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Lock:
    """One controller command at a time per session."""

    def __init__(self, path: Path):
        self.path = path
        self._acquired = False

    def _create_atomically(self, pid_bytes: bytes) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent), prefix=self.path.name + ".", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(pid_bytes)
                handle.flush()
            try:
                os.link(tmp_name, self.path)
                return
            except FileExistsError:
                raise
            except OSError:
                lock_fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(lock_fd, "wb") as lock_handle:
                    lock_handle.write(pid_bytes)
                    lock_handle.flush()
        finally:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass

    def _try_stale_takeover(self) -> bool:
        """Serialize stale-lock eviction behind an exclusive gate file to avoid TOCTOU races."""
        gate = self.path.parent / f"{self.path.name}.takeover"
        try:
            gate_fd = os.open(str(gate), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(gate_fd)
        except FileExistsError:
            try:
                if (time.time() - gate.stat().st_mtime) > EMPTY_LOCK_GRACE_SECONDS:
                    gate.unlink()
            except OSError:
                pass
            return False
        except OSError:
            return False
        try:
            # Re-verify staleness inside the gate so a live winner's lock is never evicted.
            if not self._stale():
                return False
            tombstone = self.path.parent / f"{self.path.name}.stale.{os.getpid()}.{time.time_ns()}"
            try:
                os.rename(self.path, tombstone)
            except OSError:
                return False
            try:
                tombstone.unlink()
            except OSError:
                pass
            return True
        finally:
            try:
                gate.unlink()
            except OSError:
                pass

    def __enter__(self) -> "Lock":
        pid_bytes = str(os.getpid()).encode("ascii")
        for _ in range(3):
            try:
                self._create_atomically(pid_bytes)
                self._acquired = True
                return self
            except FileExistsError:
                if self._stale():
                    if self._try_stale_takeover():
                        continue
                try:
                    pid = self.path.read_text(encoding="utf-8", errors="replace").strip() or "?"
                except OSError:
                    continue
                raise LockContentionError(
                    f"another controller command (pid {pid}) is running in this session; wait for it to finish"
                ) from None
        raise LockContentionError(f"could not acquire {self.path}")

    def _stale(self) -> bool:
        try:
            raw = self.path.read_text(encoding="utf-8", errors="replace").strip()
            stat = self.path.stat()
        except OSError:
            return False
        if not raw:
            return (time.time() - stat.st_mtime) > EMPTY_LOCK_GRACE_SECONDS
        try:
            pid = int(raw)
        except ValueError:
            return (time.time() - stat.st_mtime) > EMPTY_LOCK_GRACE_SECONDS
        return not pid_alive(pid)

    def __exit__(self, *exc: Any) -> None:
        if not self._acquired:
            return
        self._acquired = False
        try:
            if self.path.read_text(encoding="utf-8", errors="replace").strip() == str(os.getpid()):
                self.path.unlink()
        except OSError:
            pass


@dataclass
class StackEntry:
    commit: str
    metric: float


class State:
    """Replay of log.jsonl: the log is the only source of truth."""

    def __init__(self) -> None:
        self.config: Optional[Dict[str, Any]] = None
        self.baseline: Optional[Dict[str, Any]] = None
        self.stack: List[StackEntry] = []
        self.trials: List[Dict[str, Any]] = []
        self.undone_commits: Set[str] = set()
        self.notes: Dict[int, List[str]] = {}
        self.stop: Optional[Dict[str, Any]] = None
        self.max_iterations: Optional[int] = None
        self.deadline: Optional[str] = None
        self.target: Optional[float] = None
        self.patience: Optional[int] = None
        self.noise: List[float] = []
        self.next_run = 1
        self.started: Optional[str] = None

    @property
    def best_commit(self) -> str:
        return self.stack[-1].commit

    @property
    def best_metric(self) -> float:
        return self.stack[-1].metric

    @property
    def direction(self) -> str:
        return self.config["metric"]["direction"] if self.config else "lower"

    def is_undone(self, trial: Dict[str, Any]) -> bool:
        commit = trial.get("commit")
        return trial.get("status") == "keep" and bool(commit) and commit in self.undone_commits

    def effective_status(self, trial: Dict[str, Any]) -> str:
        return "undone" if self.is_undone(trial) else str(trial["status"])

    def streak(self) -> int:
        count = 0
        for trial in reversed(self.trials):
            if self.effective_status(trial) == "keep":
                break
            count += 1
        return count

    def counts(self) -> Dict[str, int]:
        counts = {"keep": 0, "discard": 0, "crash": 0, "timeout": 0, "checks_failed": 0}
        for trial in self.trials:
            status = self.effective_status(trial)
            counts[status] = counts.get(status, 0) + 1
        return counts

    def noise_floor(self) -> Optional[float]:
        return median(self.noise) if self.noise else None


def replay(entries: List[Dict[str, Any]]) -> State:
    state = State()
    for entry in entries:
        kind = entry.get("type")
        if kind == "config":
            state.config = entry
            state.baseline = None
            state.stack = []
            state.trials = []
            state.undone_commits = set()
            state.notes = {}
            state.stop = None
            state.noise = []
            state.max_iterations = entry.get("max_iterations")
            state.deadline = entry.get("deadline")
            state.target = entry.get("target")
            state.patience = entry.get("patience")
            state.started = entry.get("time")
        elif kind == "baseline":
            state.baseline = entry
            state.stack = [StackEntry(entry["commit"], float(entry["metric"]))]
        elif kind == "trial":
            state.trials.append(entry)
            if entry["status"] == "keep":
                state.stack.append(StackEntry(entry["commit"], float(entry["metric"])))
        elif kind == "recheck":
            if state.stack:
                state.stack[-1].metric = float(entry["metric"])
        elif kind == "undo":
            if len(state.stack) > 1:
                dropped = state.stack.pop()
                state.undone_commits.add(dropped.commit)
        elif kind == "stop":
            state.stop = entry
        elif kind == "resume":
            state.stop = None
            for key in ("max_iterations", "deadline", "target", "patience"):
                if key in entry:
                    setattr(state, key, entry[key])
        elif kind == "note":
            state.notes.setdefault(entry.get("run") or 0, []).append(entry["text"])
        if kind in ("baseline", "trial", "recheck") and entry.get("noise") is not None:
            state.noise.append(float(entry["noise"]))
        if kind == "trial":
            state.next_run = max(state.next_run, int(entry["run"]) + 1)
    return state


def stop_condition(state: State, session: Session) -> Optional[Tuple[str, str]]:
    """Single canonical evaluator for live stop rules: returns `(by, reason)` or None."""
    if state.config is None or state.baseline is None:
        return None
    if state.target is not None and reached(state.best_metric, float(state.target), state.direction):
        return "target", f"best {fmt(state.best_metric)} meets target {fmt(state.target)}"
    if session.stop_file.exists():
        return "user", f"stop requested ({session.rel(session.stop_file)} exists)"
    if state.deadline and utcnow() >= from_iso(state.deadline):
        return "budget", "time budget used up"
    if state.max_iterations is not None and len(state.trials) >= state.max_iterations:
        return "limit", f"iteration limit {state.max_iterations} reached"
    if state.patience is not None and state.streak() >= int(state.patience):
        return "patience", f"{state.streak()} trials in a row without a keep"
    return None


def effective(state: State, session: Session) -> Tuple[str, str]:
    """(status, reason): active, stopped, complete, or none."""
    if state.config is None or state.baseline is None:
        return "none", "no session; run init"
    if state.stop:
        status = "complete" if state.stop.get("by") == "target" else "stopped"
        return status, state.stop.get("reason", "")
    cond = stop_condition(state, session)
    if cond is not None:
        by, reason = cond
        return ("complete" if by == "target" else "stopped"), reason
    return "active", ""


def load_session(repo_arg: Optional[str], *, ensure_exclude: bool = False) -> Tuple[Path, Session, State]:
    repo = find_repo(repo_arg)
    session = Session(repo)
    state = replay(session.read())
    if state.config is None or state.baseline is None:
        raise ARError(f"no autoresearch session in {repo}; start one with `init` (see SKILL.md)")
    if ensure_exclude:
        ensure_excluded(repo)
    return repo, session, state
