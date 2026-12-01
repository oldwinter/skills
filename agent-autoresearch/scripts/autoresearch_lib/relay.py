"""Multi-worker headless relay orchestration for overnight autoresearch runs."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from autoresearch_lib.common import (
    ARError,
    LockContentionError,
    PRESETS,
    SKILL_DIR,
    fmt,
    require_positive,
)
from autoresearch_lib.engine import run_trial
from autoresearch_lib.git_ops import branch_name, head_sha, revert_to, snapshot, tree_of
from autoresearch_lib.report import progress_line
from autoresearch_lib.runner import kill_tree, pending_trial_pid, popen_group_kwargs, wait_trial
from autoresearch_lib.state import Lock, effective, load_session, replay

WORKER_NUM_RE = re.compile(r"^worker-(\d+)\.")

WORKER_PROMPT = """You are relay worker {worker} in an agent-autoresearch session: an autonomous loop that improves one metric through measured, reversible experiments. No human is watching, so decide for yourself and never ask questions.

Repository: {repo}
Goal: {goal}
Metric: {metric} ({direction} is better). Baseline {baseline}, best so far {best} after {trials} trials.
Controller: {ar}
Method (read the "Experiment loop" section if you need detail): {skill}

1. Orient: run `{ar} status`, then read {program} and {ideas}.
2. Run up to {per_worker} experiments, starting the first within a few steps. For each: pick one hypothesis from the evidence, edit files inside the scope, then run
   `{ar} trial --description "<what you changed>" --hypothesis "<why it should help>"`
   The controller measures, keeps or reverts, commits, and logs. Read its verdict before choosing the next experiment. Screening variants on a quick private probe is fine, but only `trial` adopts a change; note what screening ruled out.
3. Before you exit, record what you learned under "What's been tried" in {program} and append deferred ideas to {ideas}.

The controller owns git: leave commits, resets, stashes, and branch switches to it. Leave the measurement and protected files as they are. Exit as soon as the controller reports the session stopped or complete.
{extra}"""


def _shell_quote(value: str) -> str:
    if os.name == "nt":
        return subprocess.list2cmdline([value])
    return shlex.quote(value)


def _render_agent_cmd(command: str, prompt_file: Path, prompt: str, *, platform_name: Optional[str] = None) -> Tuple[str, bool]:
    """Expand `{prompt_file}` / `{prompt}` in a single pass; return `(argv, use_stdin)`."""
    has_prompt_arg = "{prompt}" in command
    has_prompt_file = "{prompt_file}" in command
    if has_prompt_arg and (platform_name or os.name) == "nt":
        raise ARError(
            "on Windows, cmd.exe cannot safely pass multiline {prompt} arguments; use {prompt_file} or stdin"
        )
    replacements = {
        "{prompt_file}": _shell_quote(str(prompt_file)),
        "{prompt}": _shell_quote(prompt),
    }
    argv = re.sub(
        r"\{prompt_file\}|\{prompt\}",
        lambda m: replacements[m.group(0)],
        command,
    )
    return argv, not (has_prompt_arg or has_prompt_file)


def _next_worker_number(relay_dir: Path) -> int:
    highest = 0
    if relay_dir.is_dir():
        for entry in relay_dir.iterdir():
            match = WORKER_NUM_RE.match(entry.name)
            if match:
                highest = max(highest, int(match.group(1)))
    return highest + 1


def worker_command(agent: str, agent_cmd: Optional[str], model: Optional[str]) -> Tuple[Any, bool]:
    """Returns (command, shell). Prompt goes to stdin unless the template names {prompt} or {prompt_file}."""
    if agent_cmd:
        return agent_cmd, True
    preset = PRESETS.get(agent)
    if preset is None:
        raise ARError(f"unknown --agent {agent!r}; choose {', '.join(PRESETS)} or pass --agent-cmd")
    argv = list(preset["argv"])
    if model:
        argv += preset["model"] + [model]
    argv += preset.get("tail", [])
    if shutil.which(argv[0]) is None:
        raise ARError(f"{argv[0]} is not on PATH; install it or pass --agent-cmd")
    return argv, False


def run_relay(
    *,
    repo_arg: Optional[str] = None,
    agent: str = "claude",
    agent_cmd: Optional[str] = None,
    model: Optional[str] = None,
    trials_per_worker: int = 5,
    max_workers: int = 100,
    worker_timeout: float = 3600.0,
    prompt_extra: Optional[str] = None,
) -> int:
    require_positive(trials_per_worker, "--trials-per-worker")
    require_positive(max_workers, "--max-workers")
    require_positive(worker_timeout, "--worker-timeout")

    repo, session, state = load_session(repo_arg, ensure_exclude=True)
    command, shell = worker_command(agent, agent_cmd, model)
    session.relay.mkdir(parents=True, exist_ok=True)
    idle = 0
    with Lock(session.dir / "relay.lock"):
        start_num = _next_worker_number(session.relay)
        for offset in range(max_workers):
            worker = start_num + offset
            state = replay(session.read())
            status, reason = effective(state, session)
            if status != "active":
                print(f"relay: session {status} ({reason}); done")
                break
            assert state.config is not None and state.baseline is not None
            before = len(state.trials)
            ar_cmd = (
                f"sh {_shell_quote(str(session.launcher))}"
                if os.name == "nt"
                else _shell_quote(str(session.launcher))
            )
            prompt = WORKER_PROMPT.format(
                worker=worker,
                repo=repo,
                goal=state.config["goal"],
                metric=state.config["metric"]["name"],
                direction=state.direction,
                baseline=fmt(state.baseline["metric"]),
                best=fmt(state.best_metric),
                trials=before,
                ar=ar_cmd,
                skill=SKILL_DIR / "SKILL.md",
                program=session.program,
                ideas=session.ideas,
                per_worker=trials_per_worker,
                extra=(prompt_extra + "\n") if prompt_extra else "",
            )
            stem = session.relay / f"worker-{worker:03d}"
            prompt_file = stem.with_suffix(".prompt.md")
            prompt_file.write_text(prompt, encoding="utf-8")
            argv: Any = command
            stdin_text: Optional[str] = prompt
            if shell:
                argv, use_stdin = _render_agent_cmd(command, prompt_file, prompt)
                if not use_stdin:
                    stdin_text = None
            print(f"relay: worker {worker} starting ({'custom command' if shell else ' '.join(command)})", flush=True)
            started = time.monotonic()
            popen_kwargs: Dict[str, Any] = {
                "shell": shell,
                "cwd": str(repo),
                "stdin": subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                "stderr": subprocess.STDOUT,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                **popen_group_kwargs(),
            }
            with stem.with_suffix(".log").open("w", encoding="utf-8") as log:
                proc = subprocess.Popen(argv, stdout=log, **popen_kwargs)
                try:
                    proc.communicate(input=stdin_text, timeout=worker_timeout)
                except subprocess.TimeoutExpired:
                    kill_tree(proc)
                    if proc.stdin is not None:
                        try:
                            proc.stdin.close()
                        except OSError:
                            pass
                    print(f"relay: worker {worker} hit the {worker_timeout}s worker timeout", flush=True)
                except KeyboardInterrupt:
                    kill_tree(proc)
                    print("relay: interrupted")
                    return 130

            # If the worker launched `trial --detach` and exited, wait for it before
            # inspecting leftovers so relay never wipes the tree out from under it.
            detached_pid = pending_trial_pid(session)
            if detached_pid is not None:
                print(f"relay: worker {worker} left detached trial (pid {detached_pid}) running; waiting", flush=True)
                measure_budget = float(state.config.get("timeout") or 600) * max(1, int(state.config.get("runs") or 1))
                checks_budget = (
                    float(state.config.get("checks_timeout") or state.config.get("timeout") or 600)
                    if state.config.get("checks")
                    else 0.0
                )
                wait_trial(session, timeout=measure_budget + checks_budget + 60.0)
                if pending_trial_pid(session) is not None:
                    print(
                        f"relay: detached trial (pid {detached_pid}) is still running; stopping relay without reverting",
                        flush=True,
                    )
                    return 1

            state = replay(session.read())
            assert state.config is not None
            if branch_name(repo) != state.config["branch"]:
                print(
                    f"relay: worker {worker} left HEAD off the session branch {state.config['branch']}; "
                    "stopping. Inspect the repository by hand."
                )
                return 1
            leftover = snapshot(repo) != tree_of(repo, state.best_commit) or head_sha(repo) != state.best_commit
            if leftover:
                if effective(state, session)[0] == "active":
                    print(f"relay: worker {worker} left unevaluated changes; evaluating them", flush=True)
                    try:
                        run_trial(
                            repo_arg=str(repo),
                            description=f"relay worker {worker}: changes left without a trial",
                        )
                    except LockContentionError as exc:
                        print(f"relay: {exc}; stopping without reverting working tree", flush=True)
                        return 1
                    except ARError as exc:
                        print(f"relay: could not evaluate leftovers ({exc}); reverting to the best commit")
                        revert_to(repo, state.best_commit)
                else:
                    print(
                        f"relay: worker {worker} left unevaluated changes after session stopped; "
                        "reverting to the best commit",
                        flush=True,
                    )
                    revert_to(repo, state.best_commit)
            state = replay(session.read())
            made = len(state.trials) - before
            elapsed = (time.monotonic() - started) / 60
            print(
                f"relay: worker {worker} exit {proc.returncode} after {elapsed:.1f} min, "
                f"{made} trial(s); {progress_line(state, session)}",
                flush=True,
            )
            idle = idle + 1 if made == 0 else 0
            if idle >= 2:
                print(
                    f"relay: two workers in a row ran no trial; stopping. Inspect {session.rel(stem.with_suffix('.log'))}"
                )
                break
    state = replay(session.read())
    print(f"relay finished: {progress_line(state, session)}")
    return 0
