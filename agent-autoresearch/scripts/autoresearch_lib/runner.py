"""Measurement execution, checks, metric parsing, detached trial lifecycle, hooks, and templates."""

from __future__ import annotations

import json
import math
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from autoresearch_lib.common import (
    ARError,
    HOOK_OUTPUT_LIMIT,
    HOOK_TIMEOUT,
    METRIC_RE,
    NOISE_PROBE_SECONDS,
    SCRIPT,
    ar_hint,
    mad,
    median,
    require_non_negative,
    tail,
    to_number,
)
from autoresearch_lib.git_ops import diff_paths, snapshot
from autoresearch_lib.state import Session, State, pid_alive

WINDOWS_HOOK_EXTS = frozenset({".sh", ".bat", ".cmd", ".exe", ".ps1"})

PROGRAM_TEMPLATE = """# Autoresearch program: {goal}

Living brief for this session. A fresh agent resumes from this file plus
`{ar} status`. Humans steer the research by editing it.

## Objective
{goal}

## Metric
- Primary: `{metric}`{unit} ({direction} is better). Baseline {baseline}. Target: {target}.
- Measure: `{measure}` ({runs} run(s) per trial, median; timeout {timeout}s)
- Checks: {checks}
- Secondary metrics: {secondary}

## Scope
- Editable: {scope}
- Protected: {protect}

## Constraints
- (fill in: rules the experiments must respect, e.g. no new dependencies, keep the public API)

## Strategy notes
- (fill in: what produces the metric, where the cost or error comes from, the first hypotheses worth testing)

## What's been tried
- (update every few trials and after each keep: wins, dead ends with the reason they failed, open questions)
"""

IDEAS_TEMPLATE = """# Ideas backlog

Deferred hypotheses worth testing later. Prune entries once tried; note why.

"""


class CommandResult:
    def __init__(self, returncode: Optional[int], timed_out: bool, duration: float, stdout: str, stderr: str):
        self.returncode = returncode
        self.timed_out = timed_out
        self.duration = duration
        self.stdout = stdout
        self.stderr = stderr


def popen_group_kwargs() -> Dict[str, Any]:
    """Cross-platform process-group creation kwargs so child trees can be killed cleanly."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _combined_tail(result: CommandResult) -> str:
    return tail(result.stdout + ("\n" + result.stderr if result.stderr else ""))


def kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=5)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            pass
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def run_command(command: str, cwd: Path, timeout: float, log_path: Path, env_extra: Dict[str, str]) -> CommandResult:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    kwargs: Dict[str, Any] = {
        "cwd": str(cwd),
        "shell": True,
        "stdin": subprocess.DEVNULL,
        "env": dict(os.environ, **env_extra),
        **popen_group_kwargs(),
    }
    if os.name != "nt":
        bash = shutil.which("bash")
        if bash:
            kwargs["executable"] = bash
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        started = time.monotonic()
        proc = subprocess.Popen(command, stdout=out, stderr=err, **kwargs)
        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_tree(proc)
        except KeyboardInterrupt:
            kill_tree(proc)
            raise
        duration = time.monotonic() - started
        out.seek(0)
        err.seek(0)
        stdout = out.read().decode("utf-8", "replace")
        stderr = err.read().decode("utf-8", "replace")
    log_path.write_text(
        f"$ {command}\n# exit={proc.returncode} timed_out={timed_out} seconds={duration:.2f}\n"
        f"--- stdout ---\n{stdout}\n--- stderr ---\n{stderr}",
        encoding="utf-8",
    )
    return CommandResult(proc.returncode, timed_out, duration, stdout, stderr)


def parse_metrics(stdout: str, stderr: str, primary: str) -> Dict[str, float]:
    """`METRIC name=value` lines win; otherwise the final stdout line (number or JSON object)."""
    found: Dict[str, float] = {}
    for text in (stdout, stderr):
        for line in text.splitlines():
            match = METRIC_RE.match(line)
            if match:
                value = to_number(match.group(2))
                if value is not None:
                    found[match.group(1)] = value
    if found:
        return found
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    if not lines:
        return {}
    last = lines[-1]
    value = to_number(last)
    if value is not None:
        return {primary: value}
    if last.startswith("{"):
        try:
            payload = json.loads(last)
        except json.JSONDecodeError:
            return {}
        if isinstance(payload, dict):
            return {
                key: float(item)
                for key, item in payload.items()
                if isinstance(item, (int, float)) and not isinstance(item, bool) and math.isfinite(item)
            }
    return {}


def measure(session: Session, config: Dict[str, Any], label: str, runs: int, probe: bool = False) -> Dict[str, Any]:
    name = config["metric"]["name"]
    samples: List[Dict[str, float]] = []
    logs: List[str] = []
    total = 0.0
    wanted = runs
    while len(samples) < wanted:
        index = len(samples) + 1
        suffix = "" if wanted == 1 and not probe else f"-{index}"
        log_path = session.logs / f"{label}-measure{suffix}.log"
        env = {"AUTORESEARCH_DIR": str(session.dir), "AUTORESEARCH_RUN": label}
        result = run_command(config["measure"], session.repo, float(config["timeout"]), log_path, env)
        logs.append(session.rel(log_path))
        total += result.duration
        failure = None
        if result.timed_out:
            failure = ("timeout", f"measure timed out after {config['timeout']}s")
        elif result.returncode != 0:
            failure = ("crash", f"measure exited {result.returncode}")
        metrics = {} if failure else parse_metrics(result.stdout, result.stderr, name)
        if failure is None and name not in metrics:
            failure = ("crash", f"measure printed no `METRIC {name}=<number>` line and no final numeric line")
        if failure:
            return {
                "ok": False,
                "status": failure[0],
                "reason": failure[1],
                "tail": _combined_tail(result),
                "logs": logs,
                "duration": round(total, 3),
            }
        samples.append(metrics)
        if probe and len(samples) == 1 and wanted == 1 and result.duration <= NOISE_PROBE_SECONDS:
            wanted = 3
    values = [sample[name] for sample in samples]
    secondary: Dict[str, float] = {}
    for sample in samples:
        for key in sample:
            if key != name and key not in secondary:
                secondary[key] = median([s[key] for s in samples if key in s])
    return {
        "ok": True,
        "metric": median(values),
        "metrics": secondary,
        "samples": values if len(values) > 1 else None,
        "noise": mad(values) if len(values) >= 3 else None,
        "logs": logs,
        "duration": round(total, 3),
    }


def measure_and_guard(
    session: Session,
    config: Dict[str, Any],
    label: str,
    runs: int,
    tree_before: str,
    *,
    probe: bool = False,
) -> Dict[str, Any]:
    """Run measure() and detect any working-tree side effects, clearing corrupt metric/noise."""
    result = measure(session, config, label, runs, probe=probe)
    after_tree = snapshot(session.repo)
    if after_tree != tree_before:
        dirty = diff_paths(session.repo, tree_before, after_tree)
        result = {
            "ok": False,
            "status": "crash",
            "side_effect": True,
            "dirty_paths": dirty,
            "reason": (
                "the measure command changed the working tree ("
                + ", ".join(dirty[:10])
                + "); measurements must be side-effect free"
            ),
            "tail": "",
            "logs": result["logs"],
            "duration": result["duration"],
        }
    return result


def run_checks(
    session: Session,
    config: Dict[str, Any],
    label: str,
    tree_before: Optional[str] = None,
) -> Dict[str, Any]:
    log_path = session.logs / f"{label}-checks.log"
    env = {"AUTORESEARCH_DIR": str(session.dir), "AUTORESEARCH_RUN": label}
    timeout = float(config.get("checks_timeout") or config["timeout"])
    result = run_command(config["checks"], session.repo, timeout, log_path, env)
    ok = not result.timed_out and result.returncode == 0
    report: Dict[str, Any] = {"ok": ok, "seconds": round(result.duration, 2), "log": session.rel(log_path)}
    if not ok:
        report["reason"] = f"timed out after {timeout:g}s" if result.timed_out else f"exit {result.returncode}"
        report["tail"] = _combined_tail(result)
    if tree_before is not None:
        after_tree = snapshot(session.repo)
        if after_tree != tree_before:
            dirty = diff_paths(session.repo, tree_before, after_tree)
            report["side_effect"] = True
            report["dirty_paths"] = dirty
            if ok:
                report.update(
                    ok=False,
                    reason="checks changed files in the working tree (" + ", ".join(dirty[:10]) + ")",
                    tail="",
                )
    return report


def pending_trial_pid(session: Session) -> Optional[int]:
    """Return the live PID of a detached trial if one is currently running, else None."""
    if not session.pending_pid.exists():
        return None
    try:
        pid = int(session.pending_pid.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return pid if pid > 0 and pid_alive(pid) else None


def detach_trial(
    session: Session,
    *,
    description: str,
    hypothesis: Optional[str] = None,
    asi: Optional[List[str]] = None,
    simplification: bool = False,
    revisits: Optional[int] = None,
) -> int:
    """Spawn a detached `trial` subprocess; caller must hold session Lock briefly around spawn."""
    existing_pid = pending_trial_pid(session)
    if existing_pid is not None:
        raise ARError("a detached trial is already running; use `wait`")
    for stale_path in (session.pending_exit,):
        if stale_path.exists():
            try:
                stale_path.unlink()
            except OSError:
                pass
    argv = ["--repo", str(session.repo), "trial", f"--description={description}"]
    if hypothesis:
        argv.append(f"--hypothesis={hypothesis}")
    for pair in asi or []:
        argv.append(f"--asi={pair}")
    if simplification:
        argv.append("--simplification")
    if revisits is not None:
        argv += ["--revisits", str(revisits)]
    # Run via a tiny inline wrapper that waits for the parent's spawn lock to release
    # (preventing spurious LockContentionError under preemption) and records the exact exit code.
    wrapper = (
        "import pathlib, subprocess, sys, time\n"
        "exit_p, lock_p, parent_pid = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]\n"
        "deadline = time.monotonic() + 5.0\n"
        "while time.monotonic() < deadline:\n"
        "    try:\n"
        "        holder = lock_p.read_text(encoding='utf-8').strip()\n"
        "    except OSError:\n"
        "        break\n"
        "    if holder != parent_pid:\n"
        "        break\n"
        "    time.sleep(0.01)\n"
        "p = subprocess.run(sys.argv[4:])\n"
        "exit_p.write_text(str(p.returncode), encoding='utf-8')\n"
        "sys.exit(p.returncode)\n"
    )
    popen_kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "cwd": str(session.repo),
        **popen_group_kwargs(),
    }
    with session.pending_out.open("w", encoding="utf-8") as out:
        proc = subprocess.Popen(
            [
                sys.executable or "python3",
                "-c",
                wrapper,
                str(session.pending_exit),
                str(session.dir / "lock"),
                str(os.getpid()),
                sys.executable or "python3",
                str(SCRIPT),
                *argv,
            ],
            stdout=out,
            stderr=subprocess.STDOUT,
            **popen_kwargs,
        )
    session.pending_pid.write_text(str(proc.pid), encoding="utf-8")
    ar = ar_hint(session.rel(session.launcher))
    print(f"Trial running in the background (pid {proc.pid}). Collect the verdict with `{ar} wait`.")
    return 0


def wait_trial(session: Session, timeout: float = 500.0) -> int:
    """Wait for a detached trial to finish, print its output once, and return its exit code."""
    require_non_negative(timeout, "--timeout")
    if not session.pending_pid.exists():
        if session.pending_out.exists():
            text = session.pending_out.read_text(encoding="utf-8", errors="replace").rstrip()
            try:
                session.pending_out.unlink()
            except OSError:
                pass
            if text:
                print(text)
            if session.pending_exit.exists():
                try:
                    code = int(session.pending_exit.read_text(encoding="utf-8").strip())
                except (OSError, ValueError):
                    code = 0
                try:
                    session.pending_exit.unlink()
                except OSError:
                    pass
                return code
            return 0
        raise ARError("no detached trial to wait for")
    try:
        raw_pid = session.pending_pid.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        raw_pid = ""
    try:
        pid = int(raw_pid) if raw_pid else 0
    except ValueError:
        pid = 0
    deadline = time.monotonic() + timeout
    sleep_s = 0.05
    while pid > 0 and pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(min(sleep_s, max(0.0, deadline - time.monotonic())))
        sleep_s = min(sleep_s * 2, 0.5)
    if pid > 0 and pid_alive(pid):
        print(f"trial (pid {pid}) is still running; run `wait` again")
        return 0
    try:
        session.pending_pid.unlink()
    except FileNotFoundError:
        pass
    if session.pending_out.exists():
        text = session.pending_out.read_text(encoding="utf-8", errors="replace").rstrip()
        try:
            session.pending_out.unlink()
        except OSError:
            pass
        if text:
            print(text)
    if session.pending_exit.exists():
        try:
            code = int(session.pending_exit.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            code = 0
        try:
            session.pending_exit.unlink()
        except OSError:
            pass
        return code
    return 0


def write_launcher(session: Session) -> None:
    script = shlex.quote(str(SCRIPT))
    python = shlex.quote(sys.executable or "python3")
    content = (
        "#!/bin/sh\n"
        "# agent-autoresearch controller for this session (generated by init)\n"
        f"PY={python}\n"
        '[ -x "$PY" ] || PY=python3\n'
        'DIR=$(cd "$(dirname "$0")" && (pwd -W 2>/dev/null || pwd))\n'
        f'exec "$PY" {script} --repo "$DIR/.." "$@"\n'
    )
    with session.launcher.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)
    session.launcher.chmod(0o755)


def _is_runnable_hook(path: Path) -> bool:
    if not path.is_file():
        return False
    if os.name == "nt":
        return path.suffix.lower() in WINDOWS_HOOK_EXTS
    return os.access(path, os.X_OK)


def _hook_command(hook: Path) -> List[str]:
    if os.name == "nt":
        ext = hook.suffix.lower()
        if ext == ".sh":
            return ["sh", str(hook)]
        if ext == ".ps1":
            shell = shutil.which("pwsh") or "powershell"
            return [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(hook)]
    return [str(hook)]


def run_hooks(session: Session, state: State, entry: Dict[str, Any]) -> None:
    if not session.hooks.is_dir():
        return
    assert state.config is not None and state.baseline is not None
    snapshot_info = {
        "goal": state.config["goal"],
        "metric_name": state.config["metric"]["name"],
        "direction": state.direction,
        "baseline_metric": state.baseline["metric"],
        "best_metric": state.best_metric,
        "run_count": len(state.trials),
    }
    payloads = {
        "after": {"event": "after", "cwd": str(session.repo), "run_entry": entry, "session": snapshot_info},
        "before": {
            "event": "before",
            "cwd": str(session.repo),
            "next_run": state.next_run,
            "last_run": entry,
            "session": snapshot_info,
        },
    }
    for stage in ("after", "before"):
        hooks = sorted(p for p in session.hooks.iterdir() if p.stem == stage and _is_runnable_hook(p))
        for hook in hooks[:1]:
            cmd = _hook_command(hook)
            try:
                proc = subprocess.run(
                    cmd,
                    input=json.dumps(payloads[stage]),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=HOOK_TIMEOUT,
                    cwd=str(session.repo),
                )
                text = proc.stdout.strip()[:HOOK_OUTPUT_LIMIT]
                if proc.returncode != 0:
                    text = f"(hook exited {proc.returncode}) {proc.stderr.strip()[:500]}"
            except subprocess.TimeoutExpired:
                text = f"(hook timed out after {HOOK_TIMEOUT}s)"
            except OSError as exc:
                text = f"(hook failed to start: {exc.strerror or exc})"
            if text:
                print(f"hook {stage}: {text}")
