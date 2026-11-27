"""Measurement execution, checks, metric parsing, hooks, and side-file templates."""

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
    HOOK_OUTPUT_LIMIT,
    HOOK_TIMEOUT,
    METRIC_RE,
    NOISE_PROBE_SECONDS,
    SCRIPT,
    mad,
    median,
    tail,
    to_number,
)
from autoresearch_lib.state import Session, State

WINDOWS_HOOK_EXTS = frozenset({".sh", ".bat", ".cmd", ".exe", ".ps1"})

PROGRAM_TEMPLATE = """# Autoresearch program: {goal}

Living brief for this session. A fresh agent resumes from this file plus
`.autoresearch/ar status`. Humans steer the research by editing it.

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


def kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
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
    }
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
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
                "tail": tail(result.stdout + ("\n" + result.stderr if result.stderr else "")),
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


def run_checks(session: Session, config: Dict[str, Any], label: str) -> Dict[str, Any]:
    log_path = session.logs / f"{label}-checks.log"
    env = {"AUTORESEARCH_DIR": str(session.dir), "AUTORESEARCH_RUN": label}
    timeout = float(config.get("checks_timeout") or config["timeout"])
    result = run_command(config["checks"], session.repo, timeout, log_path, env)
    ok = not result.timed_out and result.returncode == 0
    report: Dict[str, Any] = {"ok": ok, "seconds": round(result.duration, 2), "log": session.rel(log_path)}
    if not ok:
        report["reason"] = f"timed out after {timeout:g}s" if result.timed_out else f"exit {result.returncode}"
        report["tail"] = tail(result.stdout + ("\n" + result.stderr if result.stderr else ""))
    return report


def write_launcher(session: Session) -> None:
    script = shlex.quote(str(SCRIPT))
    python = shlex.quote(sys.executable or "python3")
    content = (
        "#!/bin/sh\n"
        "# agent-autoresearch controller for this session (generated by init)\n"
        f"PY={python}\n"
        '[ -x "$PY" ] || PY=python3\n'
        'DIR=$(cd "$(dirname "$0")" && pwd)\n'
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
        "before": {"event": "before", "cwd": str(session.repo), "next_run": state.next_run, "last_run": entry, "session": snapshot_info},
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
