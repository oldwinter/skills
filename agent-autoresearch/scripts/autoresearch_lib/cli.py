"""Thin CLI argument parser and dispatch for agent-autoresearch."""

from __future__ import annotations

import argparse
import sys
from typing import List, Optional

from autoresearch_lib.common import ARError, Halt, PRESETS
from autoresearch_lib.engine import (
    add_note,
    generate_report,
    init_session,
    measure_once,
    recheck_best,
    restore_trial,
    resume_session,
    run_trial,
    stop_session,
    undo_best,
)
from autoresearch_lib.git_ops import find_repo
from autoresearch_lib.relay import run_relay
from autoresearch_lib.report import format_log, format_status
from autoresearch_lib.runner import wait_trial
from autoresearch_lib.state import Session, load_session, replay


def cmd_init(args: argparse.Namespace) -> int:
    return init_session(
        repo_arg=args.repo,
        goal=args.goal,
        metric=args.metric,
        direction=args.direction,
        unit=args.unit,
        measure_cmd=args.measure,
        checks_cmd=args.checks,
        no_checks=args.no_checks,
        scope=args.scope,
        protect=args.protect,
        target=args.target,
        max_iterations=args.max_iterations,
        budget_minutes=args.budget_minutes,
        patience=args.patience,
        runs=args.runs,
        min_delta=args.min_delta,
        min_rel=args.min_rel,
        timeout=args.timeout,
        checks_timeout=args.checks_timeout,
        branch_arg=args.branch,
        tag=args.tag,
        rebaseline=args.rebaseline,
        fresh=args.fresh,
    )


def cmd_trial(args: argparse.Namespace) -> int:
    return run_trial(
        repo_arg=args.repo,
        description=args.description,
        hypothesis=args.hypothesis,
        asi=args.asi,
        simplification=args.simplification,
        revisits=args.revisits,
        detach=args.detach,
    )


def cmd_status(args: argparse.Namespace) -> int:
    _repo, session, state = load_session(args.repo)
    print(format_status(state, session, as_json=args.json))
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    repo = find_repo(args.repo)
    session = Session(repo)
    entries = session.read()
    state = replay(entries)
    if state.config is None or state.baseline is None:
        raise ARError(f"no autoresearch session in {repo}; start one with `init` (see SKILL.md)")
    print(format_log(state, entries, show_all=args.all, as_tsv=args.tsv, as_json=args.json))
    return 0


def cmd_measure(args: argparse.Namespace) -> int:
    return measure_once(repo_arg=args.repo, runs=args.runs)


def cmd_recheck(args: argparse.Namespace) -> int:
    return recheck_best(repo_arg=args.repo, runs=args.runs)


def cmd_undo(args: argparse.Namespace) -> int:
    return undo_best(repo_arg=args.repo, reason=args.reason)


def cmd_restore(args: argparse.Namespace) -> int:
    return restore_trial(repo_arg=args.repo, run=args.run, force=args.force)


def cmd_note(args: argparse.Namespace) -> int:
    return add_note(repo_arg=args.repo, text=args.text, run=args.run)


def cmd_stop(args: argparse.Namespace) -> int:
    return stop_session(repo_arg=args.repo, reason=args.reason)


def cmd_resume(args: argparse.Namespace) -> int:
    return resume_session(
        repo_arg=args.repo,
        more=args.more,
        max_iterations=args.max_iterations,
        budget_minutes=args.budget_minutes,
        patience=args.patience,
        target=args.target,
        no_limit=args.no_limit,
        note=args.note,
    )


def cmd_wait(args: argparse.Namespace) -> int:
    repo = find_repo(args.repo)
    return wait_trial(Session(repo), timeout=args.timeout)


def cmd_report(args: argparse.Namespace) -> int:
    return generate_report(repo_arg=args.repo)


def cmd_relay(args: argparse.Namespace) -> int:
    return run_relay(
        repo_arg=args.repo,
        agent=args.agent,
        agent_cmd=args.agent_cmd,
        model=args.model,
        trials_per_worker=args.trials_per_worker,
        max_workers=args.max_workers,
        worker_timeout=args.worker_timeout,
        prompt_extra=args.prompt_extra,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="autoresearch.py",
        description="Controller for agent-autoresearch: measure, keep or revert, and log experiments.",
    )
    parser.add_argument("--repo", help="path inside the target git repository (default: current directory)")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    init = sub.add_parser("init", parents=[common], help="start a session: branch, baseline, session files")
    init.add_argument("--goal", help="what the research should achieve")
    init.add_argument("--metric", help="primary metric name as printed by the measure command")
    init.add_argument("--direction", choices=["lower", "higher"], help="which way is better")
    init.add_argument("--unit", help="display unit, e.g. ms, KB")
    init.add_argument("--measure", help="command that prints METRIC name=value lines (or a final numeric line)")
    init.add_argument("--checks", help="correctness gate run before any keep; exit 0 = pass")
    init.add_argument("--no-checks", action="store_true", help="drop the checks command (with --rebaseline)")
    init.add_argument("--scope", action="append", help="editable file or directory (repeatable; default: whole repo)")
    init.add_argument("--protect", action="append", help="file or directory trials may never change (repeatable)")
    init.add_argument("--target", type=float, help="stop as complete once the best metric reaches this")
    init.add_argument("--max-iterations", type=int, help="stop after this many trials")
    init.add_argument("--budget-minutes", type=float, help="stop starting trials after this many minutes")
    init.add_argument("--patience", type=int, help="stop after this many trials in a row without a keep")
    init.add_argument("--runs", type=int, help="measure runs per trial; the median counts (default 1)")
    init.add_argument("--min-delta", type=float, help="minimum absolute improvement that counts as a keep")
    init.add_argument("--min-rel", type=float, help="minimum relative improvement, e.g. 0.01 for 1%%")
    init.add_argument("--timeout", type=float, help="seconds before a measure run is killed (default 600)")
    init.add_argument("--checks-timeout", type=float, help="seconds before checks are killed (default: --timeout)")
    init.add_argument("--branch", help="session branch name, or 'current' to stay (default: new autoresearch/<tag>-<date>)")
    init.add_argument("--tag", help="short tag for the default branch name")
    init.add_argument("--rebaseline", action="store_true", help="new segment on this branch with a changed measurement")
    init.add_argument("--fresh", action="store_true", help="archive the existing session and start a new one")
    init.set_defaults(func=cmd_init)

    trial = sub.add_parser("trial", parents=[common], help="measure the working-tree change, then keep or revert it")
    trial.add_argument("--description", required=True, help="what this experiment changed")
    trial.add_argument("--hypothesis", help="why it should improve the metric")
    trial.add_argument("--asi", action="append", metavar="KEY=VALUE", help="extra notes for future iterations (repeatable)")
    trial.add_argument("--simplification", action="store_true", help="keep when the metric is not worse (the change simplifies code)")
    trial.add_argument("--revisits", type=int, metavar="N", help="this retries discarded trial N because an assumption changed")
    trial.add_argument("--detach", action="store_true", help="run in the background; collect the verdict with `wait`")
    trial.set_defaults(func=cmd_trial)

    status = sub.add_parser("status", parents=[common], help="session state, best result, recent trials")
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=cmd_status)

    log = sub.add_parser("log", parents=[common], help="all trials of this segment")
    log.add_argument("--tsv", action="store_true", help="tab-separated, results.tsv style")
    log.add_argument("--json", action="store_true")
    log.add_argument("--all", action="store_true", help="include earlier segments")
    log.set_defaults(func=cmd_log)

    measure_cmd = sub.add_parser("measure", parents=[common], help="measure the working tree without recording anything")
    measure_cmd.add_argument("--runs", type=int)
    measure_cmd.set_defaults(func=cmd_measure)

    recheck = sub.add_parser("recheck", parents=[common], help="re-measure the best commit and use that value")
    recheck.add_argument("--runs", type=int)
    recheck.set_defaults(func=cmd_recheck)

    undo = sub.add_parser("undo", parents=[common], help="drop the latest keep and return to the previous best")
    undo.add_argument("--reason", required=True)
    undo.set_defaults(func=cmd_undo)

    restore = sub.add_parser("restore", parents=[common], help="re-apply a trial's saved patch to the working tree")
    restore.add_argument("run", type=int)
    restore.add_argument("--force", action="store_true", help="apply on top of uncommitted changes")
    restore.set_defaults(func=cmd_restore)

    note = sub.add_parser("note", parents=[common], help="attach a learning to a trial (default: the latest)")
    note.add_argument("text")
    note.add_argument("--run", type=int)
    note.set_defaults(func=cmd_note)

    stop = sub.add_parser("stop", parents=[common], help="end the session (it can be resumed)")
    stop.add_argument("--reason", default="stopped by request")
    stop.set_defaults(func=cmd_stop)

    resume = sub.add_parser("resume", parents=[common], help="reactivate a stopped session, optionally with new limits")
    resume.add_argument("--more", type=int, help="allow this many more trials")
    resume.add_argument("--max-iterations", type=int)
    resume.add_argument("--budget-minutes", type=float, help="new time budget starting now")
    resume.add_argument("--patience", type=int, help="stop after this many trials in a row without a keep")
    resume.add_argument("--target", type=float)
    resume.add_argument("--no-limit", action="store_true", help="clear the iteration, time, and patience limits")
    resume.add_argument("--note", help="new direction for the research")
    resume.set_defaults(func=cmd_resume)

    wait = sub.add_parser("wait", parents=[common], help="wait for a detached trial and print its verdict")
    wait.add_argument("--timeout", type=float, default=500, help="seconds to block before returning (default 500)")
    wait.set_defaults(func=cmd_wait)

    report = sub.add_parser("report", parents=[common], help="write report.html and summary.md")
    report.set_defaults(func=cmd_report)

    relay = sub.add_parser("relay", parents=[common], help="drive the loop with fresh headless agent processes")
    relay.add_argument("--agent", default="claude", help="preset: " + ", ".join(PRESETS))
    relay.add_argument("--agent-cmd", help="custom shell template; prompt on stdin, or use {prompt} / {prompt_file}")
    relay.add_argument("--model", help="model passed to the preset agent")
    relay.add_argument("--trials-per-worker", type=int, default=5)
    relay.add_argument("--max-workers", type=int, default=100)
    relay.add_argument("--worker-timeout", type=float, default=3600)
    relay.add_argument("--prompt-extra", help="extra instructions appended to every worker prompt")
    relay.set_defaults(func=cmd_relay)
    return parser


def _reconfigure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: Optional[List[str]] = None) -> int:
    _reconfigure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except ARError as exc:
        print(f"error: {exc}" if not isinstance(exc, Halt) else str(exc), file=sys.stderr)
        return exc.code
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
