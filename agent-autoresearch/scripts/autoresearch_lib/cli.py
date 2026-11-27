"""CLI subcommands and argument parser for agent-autoresearch."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from autoresearch_lib.common import (
    ARError,
    FAILED,
    Halt,
    PRESETS,
    RECENT,
    SCHEMA,
    SCRIPT,
    SESSION,
    decide,
    fmt,
    from_iso,
    iso,
    norm_path,
    parse_asi,
    pct,
    reached,
    require_finite,
    require_non_negative,
    require_positive,
    short,
    slug,
    threshold,
    utcnow,
    within,
)
from autoresearch_lib.git_ops import (
    branch_name,
    commit_tree,
    diff_paths,
    ensure_excluded,
    find_repo,
    git,
    head_sha,
    is_ancestor,
    revert_to,
    snapshot,
    tree_of,
)
from autoresearch_lib.relay import run_relay
from autoresearch_lib.report import (
    print_trial,
    progress_line,
    render_html,
    render_summary,
    status_payload,
    trial_row,
)
from autoresearch_lib.runner import (
    IDEAS_TEMPLATE,
    PROGRAM_TEMPLATE,
    measure,
    run_checks,
    run_hooks,
    write_launcher,
)
from autoresearch_lib.state import Lock, Session, State, effective, load, pid_alive, replay


def _unique_archive_dir(session: Session) -> Path:
    stamp = utcnow().strftime("%Y%m%dT%H%M%SZ")
    base = session.dir / "archive" / stamp
    if not base.exists():
        return base
    index = 1
    while True:
        candidate = session.dir / "archive" / f"{stamp}-{index}"
        if not candidate.exists():
            return candidate
        index += 1


def _archive_prior_session(session: Session, skip_names: Set[str]) -> None:
    archive = _unique_archive_dir(session)
    archive.mkdir(parents=True, exist_ok=True)
    for child in list(session.dir.iterdir()):
        if child.name in skip_names:
            continue
        shutil.move(str(child), str(archive / child.name))


def cmd_init(args: argparse.Namespace) -> int:
    require_positive(args.timeout, "--timeout")
    require_positive(args.checks_timeout, "--checks-timeout")
    require_positive(args.budget_minutes, "--budget-minutes")
    require_positive(args.max_iterations, "--max-iterations")
    require_positive(args.patience, "--patience")
    require_positive(args.runs, "--runs")
    require_non_negative(args.min_delta, "--min-delta")
    require_non_negative(args.min_rel, "--min-rel")
    require_finite(args.target, "--target")

    repo = find_repo(args.repo)
    session = Session(repo)
    previous = replay(session.read())
    has_session = previous.config is not None and previous.baseline is not None
    if has_session and not (args.rebaseline or args.fresh):
        raise ARError(
            "a session already exists here (see `status`). Use `resume` to continue it, "
            "`init --rebaseline` to change the measurement on this branch, or `init --fresh` to archive it."
        )
    if args.rebaseline and not has_session:
        raise ARError("--rebaseline needs an existing session; run init without it")
    if git(repo, "ls-files", "--", SESSION).stdout.strip():
        raise ARError(f"{SESSION}/ is tracked by git; untrack it (git rm -r --cached {SESSION}) and commit first")
    ensure_excluded(repo)
    head = head_sha(repo)
    tree = snapshot(repo)
    if tree != tree_of(repo, "HEAD"):
        dirty = diff_paths(repo, "HEAD", tree)
        listed = ", ".join(dirty[:15]) + (" ..." if len(dirty) > 15 else "")
        raise ARError(f"uncommitted changes: {listed}. Commit or stash them so the baseline is reproducible.")

    if args.rebaseline:
        assert previous.config is not None
        base = {k: v for k, v in previous.config.items() if k not in ("type", "time", "segment")}
        if branch_name(repo) != base["branch"]:
            raise ARError(f"--rebaseline must run on the session branch {base['branch']}")
        if head != previous.best_commit:
            raise ARError(f"HEAD must be the best commit {short(previous.best_commit)} to rebaseline")
        config = dict(base)
        # Preserve limits updated via `resume`
        config["max_iterations"] = previous.max_iterations
        config["target"] = previous.target
        config["deadline"] = previous.deadline
        config["patience"] = previous.patience
        segment = int(previous.config["segment"]) + 1
    else:
        missing = [
            flag
            for flag, value in (("--goal", args.goal), ("--metric", args.metric), ("--measure", args.measure))
            if not value
        ]
        if missing:
            raise ARError("init needs " + ", ".join(missing))
        config = {
            "schema": SCHEMA,
            "goal": " ".join(args.goal.split()),
            "metric": {"name": args.metric, "unit": "", "direction": "lower"},
        }
        segment = 0 if args.fresh else (int(previous.config["segment"]) + 1 if previous.config else 0)

    metric = dict(config["metric"])
    if args.metric:
        metric["name"] = args.metric
    if args.unit is not None:
        metric["unit"] = args.unit
    if args.direction:
        metric["direction"] = args.direction
    elif not args.rebaseline:
        raise ARError("init needs --direction lower|higher")
    config["metric"] = metric
    if args.goal:
        config["goal"] = " ".join(args.goal.split())
    overrides = {
        "measure": args.measure,
        "checks": args.checks,
        "timeout": args.timeout,
        "checks_timeout": args.checks_timeout,
        "runs": args.runs,
        "min_delta": args.min_delta,
        "min_rel": args.min_rel,
        "target": args.target,
        "max_iterations": args.max_iterations,
        "patience": args.patience,
    }
    for key, value in overrides.items():
        if value is not None:
            config[key] = value
    if args.no_checks:
        config["checks"] = None
    if args.scope:
        config["scope"] = [norm_path(repo, p) for p in args.scope]
    if args.protect:
        config["protect"] = [norm_path(repo, p) for p in args.protect]
    config.setdefault("scope", ["."])
    config.setdefault("protect", [])
    config.setdefault("checks", None)
    config.setdefault("timeout", 600)
    config.setdefault("runs", 1)
    config.setdefault("min_delta", 0.0)
    if args.budget_minutes is not None:
        config["deadline"] = iso(utcnow() + dt.timedelta(minutes=args.budget_minutes))
        config["budget_minutes"] = args.budget_minutes
    if int(config["runs"]) < 1:
        raise ARError("--runs must be at least 1")
    overlap = [p for p in config["scope"] if p != "." and within(p, config["protect"])]
    if overlap:
        raise ARError(f"scope paths are inside protected paths: {', '.join(overlap)}")

    session.dir.mkdir(parents=True, exist_ok=True)
    with Lock(session.dir / "lock"):
        # Measure baseline & checks BEFORE archiving a prior session on --fresh,
        # so a failing baseline never wipes out the existing session.
        staging_logs = session.logs if not (args.fresh and has_session) else (session.dir / ".fresh-logs")
        if staging_logs != session.logs and staging_logs.exists():
            shutil.rmtree(staging_logs, ignore_errors=True)
        staging_logs.mkdir(parents=True, exist_ok=True)
        orig_logs = session.logs
        session.logs = staging_logs
        try:
            label = f"seg{segment}-baseline"
            result = measure(
                session, config, label, int(config["runs"]), probe=args.runs is None and not args.rebaseline
            )
            if snapshot(repo) != tree:
                changed = diff_paths(repo, tree, snapshot(repo))
                revert_to(repo, head)
                raise ARError(
                    "the measure command changed the working tree (" + ", ".join(changed[:10]) + "); it was reverted. "
                    "Write outputs to git-ignored paths or $AUTORESEARCH_DIR, then retry."
                )
            if not result["ok"]:
                raise ARError(
                    f"baseline measurement failed: {result['reason']}\n{result['tail']}\n"
                    f"full log: {result['logs'][-1]}\nFix the measure command, then run init again."
                )
            checks = None
            if config.get("checks"):
                checks = run_checks(session, config, label)
                if snapshot(repo) != tree:
                    revert_to(repo, head)
                    raise ARError("the checks command changed the working tree; it was reverted. Make it side-effect free.")
                if not checks["ok"]:
                    raise ARError(
                        f"checks fail on the unmodified baseline ({checks['reason']}):\n{checks['tail']}\n"
                        f"full log: {checks['log']}\nFix them or choose different checks before starting."
                    )

            if args.rebaseline:
                branch = config["branch"]
            elif args.branch == "current":
                branch = branch_name(repo)
                if not branch:
                    raise ARError("HEAD is detached; pass --branch NAME to create a session branch")
            else:
                stamp = utcnow().astimezone().strftime("%Y%m%d-%H%M")
                branch = args.branch or f"autoresearch/{slug(args.tag or metric['name'])}-{stamp}"
                if git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode == 0:
                    raise ARError(f"branch {branch} already exists; pass --branch with a new name or --branch current")
                git(repo, "checkout", "-q", "-b", branch)
        finally:
            session.logs = orig_logs

        if args.fresh and has_session:
            _archive_prior_session(session, skip_names={"archive", "lock", ".fresh-logs"})
            session.logs.mkdir(parents=True, exist_ok=True)
            session.patches.mkdir(parents=True, exist_ok=True)
            moved_logs: List[str] = []
            for log_file in sorted(staging_logs.iterdir()):
                dest = session.logs / log_file.name
                shutil.move(str(log_file), str(dest))
                moved_logs.append(session.rel(dest))
            shutil.rmtree(staging_logs, ignore_errors=True)
            result["logs"] = moved_logs or result["logs"]
            if checks and checks.get("log"):
                checks["log"] = checks["log"].replace("/.fresh-logs/", "/logs/")
        else:
            session.logs.mkdir(parents=True, exist_ok=True)
            session.patches.mkdir(parents=True, exist_ok=True)

        config.update(branch=branch, base_commit=config.get("base_commit") or head)
        session.append(dict(type="config", segment=segment, **config))
        baseline: Dict[str, Any] = {
            "type": "baseline",
            "segment": segment,
            "commit": head,
            "metric": result["metric"],
            "metrics": result["metrics"],
            "samples": result["samples"],
            "noise": result["noise"],
            "duration": result["duration"],
            "logs": result["logs"],
        }
        if checks:
            baseline["checks"] = {"ok": True, "seconds": checks["seconds"], "log": checks["log"]}
        session.append(baseline)
        if config.get("target") is not None and reached(result["metric"], float(config["target"]), metric["direction"]):
            session.append({"type": "stop", "segment": segment, "by": "target", "reason": "baseline already meets the target"})

    write_launcher(session)
    unit = f" {metric['unit']}" if metric.get("unit") else ""
    if not session.program.exists():
        session.program.write_text(
            PROGRAM_TEMPLATE.format(
                goal=config["goal"],
                metric=metric["name"],
                unit=f" ({metric['unit']})" if metric.get("unit") else "",
                direction=metric["direction"],
                baseline=fmt(result["metric"]),
                target=fmt(config.get("target")) if config.get("target") is not None else "none",
                measure=config["measure"],
                runs=config["runs"],
                timeout=config["timeout"],
                checks=f"`{config['checks']}`" if config.get("checks") else "none",
                secondary=", ".join(result["metrics"]) or "none",
                scope=", ".join(config["scope"]),
                protect=", ".join(config["protect"]) or "none",
            ),
            encoding="utf-8",
        )
    if not session.ideas.exists():
        session.ideas.write_text(IDEAS_TEMPLATE, encoding="utf-8")

    word = "Rebaselined" if args.rebaseline else "Initialized"
    print(f"{word} autoresearch segment {segment} on branch {config['branch']} (base {short(head)}).")
    print(f"Baseline {metric['name']} = {fmt(result['metric'])}{unit}  ({metric['direction']} is better; {result['duration']:.1f}s)")
    if result["metrics"]:
        print("Secondary: " + "  ".join(f"{k}={fmt(v)}" for k, v in result["metrics"].items()))
    if result["samples"]:
        spread = result["noise"] or 0.0
        share = spread / abs(result["metric"]) * 100 if result["metric"] else 0.0
        print(f"Noise: {len(result['samples'])} runs, MAD {fmt(spread)} ({share:.2f}% of median)")
        if share > 0.5 and int(config["runs"]) == 1:
            print(
                "  The metric is noisy. Consider `.autoresearch/ar init --rebaseline --runs 5 "
                f"--min-delta {fmt(2 * spread)}` so noise cannot pass as progress."
            )
    if checks:
        print(f"Checks pass ({checks['seconds']}s).")
    print(f"Scope: {', '.join(config['scope'])}   Protected: {', '.join(config['protect']) or 'none'}")
    limits = []
    if config.get("max_iterations"):
        limits.append(f"{config['max_iterations']} trials")
    if config.get("deadline"):
        limits.append(f"{config.get('budget_minutes')} min")
    if config.get("target") is not None:
        limits.append(f"target {fmt(config['target'])}")
    if config.get("patience"):
        limits.append(f"patience {config['patience']}")
    print(f"Limits: {', '.join(limits) or 'none (runs until stopped)'}")
    print(f"Session files: {SESSION}/ (git-ignored via .git/info/exclude). Controller: {session.rel(session.launcher)}")
    status, reason = effective(replay(session.read()), session)
    if status != "active":
        print(f"Session is {status}: {reason}.")
    else:
        print(
            "Next: complete .autoresearch/program.md (Constraints, Strategy notes), then loop: "
            "edit -> `.autoresearch/ar trial --description \"...\"` -> repeat until the controller says stop."
        )
    return 0


def trial_message(run: int, args: argparse.Namespace, result: Dict[str, Any], config: Dict[str, Any], best: float) -> str:
    title = " ".join(args.description.split())
    lines = [f"autoresearch #{run}: {title[:72]}", ""]
    if args.hypothesis:
        lines.append(f"Hypothesis: {' '.join(args.hypothesis.split())}")
    payload = {config["metric"]["name"]: result["metric"], "best_before": best}
    payload.update(result["metrics"])
    lines.append("Result: " + json.dumps(payload, ensure_ascii=False))
    return "\n".join(lines) + "\n"


def _build_detached_argv(session: Session, args: argparse.Namespace) -> List[str]:
    argv = ["--repo", str(session.repo), "trial", "--description", args.description]
    if args.hypothesis:
        argv += ["--hypothesis", args.hypothesis]
    for pair in args.asi or []:
        argv += ["--asi", pair]
    if args.simplification:
        argv.append("--simplification")
    if args.revisits is not None:
        argv += ["--revisits", str(args.revisits)]
    return argv


def detach_trial(session: Session, args: argparse.Namespace) -> int:
    if session.pending_pid.exists():
        try:
            existing_pid = int(session.pending_pid.read_text(encoding="utf-8").strip())
            if pid_alive(existing_pid):
                raise ARError("a detached trial is already running; use `wait`")
        except (OSError, ValueError):
            pass
    if session.pending_exit.exists():
        try:
            session.pending_exit.unlink()
        except OSError:
            pass
    argv = _build_detached_argv(session, args)
    # Run via a tiny inline wrapper that records the exact exit code into pending-trial.exit
    wrapper = (
        "import subprocess, sys, pathlib;"
        "p = subprocess.run(sys.argv[2:]);"
        "pathlib.Path(sys.argv[1]).write_text(str(p.returncode), encoding='utf-8');"
        "sys.exit(p.returncode)"
    )
    popen_kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "cwd": str(session.repo),
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True
    with session.pending_out.open("w", encoding="utf-8") as out:
        proc = subprocess.Popen(
            [sys.executable or "python3", "-c", wrapper, str(session.pending_exit), sys.executable or "python3", str(SCRIPT), *argv],
            stdout=out,
            stderr=subprocess.STDOUT,
            **popen_kwargs,
        )
    session.pending_pid.write_text(str(proc.pid), encoding="utf-8")
    print(f"Trial running in the background (pid {proc.pid}). Collect the verdict with `.autoresearch/ar wait`.")
    return 0


def stop_after_trial(state: State, session: Session) -> Optional[Dict[str, Any]]:
    assert state.config is not None
    segment = state.config["segment"]
    if state.target is not None and reached(state.best_metric, float(state.target), state.direction):
        return {"type": "stop", "segment": segment, "by": "target", "reason": f"best {fmt(state.best_metric)} meets target {fmt(state.target)}"}
    if state.max_iterations is not None and len(state.trials) >= state.max_iterations:
        return {"type": "stop", "segment": segment, "by": "limit", "reason": f"iteration limit {state.max_iterations} reached"}
    if state.deadline and utcnow() >= from_iso(state.deadline):
        return {"type": "stop", "segment": segment, "by": "budget", "reason": "time budget used up"}
    if state.patience and state.streak() >= int(state.patience):
        return {"type": "stop", "segment": segment, "by": "patience", "reason": f"{state.streak()} trials in a row without a keep"}
    if session.stop_file.exists():
        return {"type": "stop", "segment": segment, "by": "user", "reason": "stop requested via STOP file"}
    return None


def cmd_trial(args: argparse.Namespace) -> int:
    # Validate --asi syntax BEFORE running a potentially long measurement
    parsed_asi = parse_asi(args.asi) or None
    if args.revisits is not None:
        require_positive(args.revisits, "--revisits")

    repo, session, state = load(args, ensure_exclude=True)
    status, reason = effective(state, session)
    if status != "active":
        raise Halt(f"session is {status}: {reason}. Stop experimenting and report (`ar report`), or `ar resume` to continue.")
    if args.detach:
        return detach_trial(session, args)
    assert state.config is not None
    config = state.config
    with Lock(session.dir / "lock"):
        branch = branch_name(repo)
        if branch != config["branch"]:
            raise ARError(
                f"the session runs on branch {config['branch']} but HEAD is on {branch or 'a detached HEAD'}; "
                f"switch back with `git switch {config['branch']}`"
            )
        best, best_metric = state.best_commit, state.best_metric
        head = head_sha(repo)
        folded = 0
        if head != best:
            if not is_ancestor(repo, best, head):
                raise ARError(
                    f"HEAD {short(head)} is not on top of the best commit {short(best)}. "
                    f"Restore it with `git reset --hard {short(best)}` (drops uncommitted edits), then retry."
                )
            folded = int(git(repo, "rev-list", "--count", f"{best}..{head}").stdout.strip())
        tree = snapshot(repo)
        changed = diff_paths(repo, best, tree)
        if not changed:
            raise ARError("no changes to evaluate: edit files in scope first (trials compare the working tree to the best commit)")
        outside = [p for p in changed if not within(p, config["scope"])]
        guarded = [p for p in changed if within(p, config["protect"])]
        if outside or guarded:
            problems = []
            if outside:
                problems.append("outside the scope " + ", ".join(config["scope"]) + ": " + ", ".join(outside))
            if guarded:
                problems.append("protected: " + ", ".join(guarded))
            raise ARError(
                "this trial touches files it may not change (" + "; ".join(problems) + "). "
                f"Restore them with `git checkout {short(best)} -- <path>` (or delete new files), then retry."
            )
        run = state.next_run
        label = f"{run:04d}"
        session.patches.mkdir(parents=True, exist_ok=True)
        patch_path = session.patches / f"{label}.patch"
        patch_path.write_text(git(repo, "diff", "--binary", best, tree).stdout, encoding="utf-8")

        result = measure(session, config, label, int(config["runs"]))
        entry: Dict[str, Any] = {
            "type": "trial",
            "segment": config["segment"],
            "run": run,
            "description": " ".join(args.description.split()),
            "hypothesis": " ".join(args.hypothesis.split()) if args.hypothesis else None,
            "asi": parsed_asi,
            "files": changed,
            "patch": session.rel(patch_path),
            "parent": best,
            "best_before": best_metric,
        }
        if args.simplification:
            entry["simplification"] = True
        if args.revisits:
            entry["revisits"] = args.revisits
        if folded:
            entry["folded_commits"] = folded
        verdict = None
        if not result["ok"]:
            status_val = result["status"]
        elif snapshot(repo) != tree:
            status_val = "crash"
            result["reason"] = "the measure command changed files in the working tree; measurements must be side-effect free"
            result["tail"] = ""
        else:
            verdict = decide(result["metric"], best_metric, config, args.simplification)
            status_val = "discard"
            if verdict != "worse":
                status_val = "keep"
                if config.get("checks"):
                    checks = run_checks(session, config, label)
                    if checks["ok"] and snapshot(repo) != tree:
                        checks.update(ok=False, reason="checks changed files in the working tree", tail="")
                    entry["checks"] = {k: checks[k] for k in ("ok", "seconds", "log", "reason") if k in checks}
                    if not checks["ok"]:
                        status_val = "checks_failed"
                        result["reason"] = f"checks failed ({checks['reason']})"
                        result["tail"] = checks.get("tail", "")
        entry.update(
            status=status_val,
            metric=result.get("metric"),
            metrics=result.get("metrics") or {},
            samples=result.get("samples"),
            noise=result.get("noise"),
            duration=result["duration"],
            logs=result["logs"],
        )
        if verdict == "simplification" and status_val == "keep":
            entry["kept_as"] = "simplification"
        if status_val in FAILED:
            entry["reason"] = result.get("reason")
        if status_val == "keep":
            entry["commit"] = commit_tree(
                repo, tree, best, head_sha(repo), config["branch"], trial_message(run, args, result, config, best_metric)
            )
        else:
            revert_to(repo, best)
            entry["commit"] = None
        session.append(entry)
        state = replay(session.read())
        stop = stop_after_trial(state, session)
        if stop:
            session.append(stop)
            state = replay(session.read())
    print_trial(session, state, entry, result)
    run_hooks(session, state, entry)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    repo, session, state = load(args)
    assert state.config is not None and state.baseline is not None
    payload = status_payload(state, session)
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    config = state.config
    metric = config["metric"]
    ar = session.rel(session.launcher)
    print(f"agent-autoresearch: {config['goal']}")
    print(
        f"state {payload['state'].upper()}"
        + (f" ({payload['reason']})" if payload["reason"] else "")
        + f" | branch {config['branch']} | segment {config['segment']}"
    )
    target = f" | target {fmt(state.target)}" if state.target is not None else ""
    print(
        f"metric {metric['name']} ({metric['direction']} is better) | baseline {fmt(state.baseline['metric'])} | "
        f"best {fmt(state.best_metric)} ({pct(state.best_metric, state.baseline['metric'])}) @ {short(state.best_commit)}{target}"
    )
    print("progress: " + progress_line(state, session) + f" | {state.streak()} without a keep")
    floor = state.noise_floor()
    if floor is not None:
        print(f"noise floor (MAD): {fmt(floor)}" + (" (deterministic)" if floor == 0 else ""))
    checks = f"`{config['checks']}`" if config.get("checks") else "none"
    print(
        f"measure: `{config['measure']}` x{config['runs']} (timeout {config['timeout']}s, "
        f"min delta {fmt(threshold(config, state.best_metric))}) | checks: {checks}"
    )
    print(f"scope: {', '.join(config['scope'])} | protected: {', '.join(config['protect']) or 'none'}")
    recent = state.trials[-RECENT:]
    if recent:
        print(f"recent trials ({len(recent)} of {len(state.trials)}; full list: {ar} log):")
        for trial in recent:
            print(trial_row(trial, state.notes, status_override=state.effective_status(trial)))
    if session.pending_pid.exists():
        print(f"a detached trial may be running; collect it with `{ar} wait`")
    print(f"files: {session.rel(session.program)} | {session.rel(session.ideas)} | {session.rel(session.log)}")
    if payload["state"] == "active":
        print(f"next: continue the loop: one hypothesis, edit in scope, `{ar} trial --description \"...\"`.")
    else:
        print(f"next: the session is {payload['state']}; report results (`{ar} report`) or `{ar} resume` to continue.")
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    repo, session, state = load(args)
    assert state.config is not None and state.baseline is not None
    entries = session.read()
    trials = [e for e in entries if e.get("type") == "trial"] if args.all else state.trials
    if args.json:
        print(json.dumps(trials, indent=2, ensure_ascii=False))
        return 0
    if args.tsv:
        keys: List[str] = []
        for trial in trials:
            for key in trial.get("metrics") or {}:
                if key not in keys:
                    keys.append(key)
        name = state.config["metric"]["name"]
        print("\t".join(["run", "commit", name, "status", *keys, "description"]))
        if args.all:
            all_undone = {e.get("commit") for e in entries if e.get("type") == "undo" and e.get("commit")}
            for entry in entries:
                if entry.get("type") == "baseline":
                    bm = entry.get("metrics") or {}
                    seg = entry.get("segment", 0)
                    print(
                        "\t".join(
                            ["0", short(entry.get("commit")), str(entry["metric"]), "baseline",
                             *[str(bm.get(k, "")) for k in keys], f"baseline (segment {seg})"]
                        )
                    )
                elif entry.get("type") == "trial":
                    metrics = entry.get("metrics") or {}
                    status_label = (
                        "undone"
                        if entry["status"] == "keep" and entry.get("commit") in all_undone
                        else entry["status"]
                    )
                    print(
                        "\t".join(
                            [str(entry["run"]), short(entry.get("commit")),
                             "" if entry.get("metric") is None else str(entry["metric"]),
                             status_label, *[str(metrics.get(k, "")) for k in keys],
                             entry["description"].replace("\t", " ")]
                        )
                    )
            return 0
        print(
            "\t".join(
                ["0", short(state.baseline["commit"]), str(state.baseline["metric"]), "baseline",
                 *[str((state.baseline.get("metrics") or {}).get(k, "")) for k in keys], "baseline"]
            )
        )
        for trial in trials:
            metrics = trial.get("metrics") or {}
            print(
                "\t".join(
                    [str(trial["run"]), short(trial.get("commit")),
                     "" if trial.get("metric") is None else str(trial["metric"]),
                     state.effective_status(trial), *[str(metrics.get(k, "")) for k in keys],
                     trial["description"].replace("\t", " ")]
                )
            )
        return 0
    print(f"baseline {fmt(state.baseline['metric'])} @ {short(state.baseline['commit'])}")
    for trial in trials:
        print(trial_row(trial, state.notes, status_override=state.effective_status(trial) if not args.all else None))
    return 0


def cmd_measure(args: argparse.Namespace) -> int:
    require_positive(args.runs, "--runs")
    repo, session, state = load(args)
    assert state.config is not None
    config = dict(state.config)
    label = "explore-" + utcnow().strftime("%Y%m%dT%H%M%S")
    result = measure(session, config, label, args.runs or int(config["runs"]))
    name = config["metric"]["name"]
    if not result["ok"]:
        print(f"measure failed: {result['reason']}\n{result['tail']}\nfull log: {result['logs'][-1]}")
        return 1
    print(f"{name} {fmt(result['metric'])} (best {fmt(state.best_metric)}: {pct(result['metric'], state.best_metric)}) [not recorded; only `trial` records]")
    if result["metrics"]:
        print("secondary: " + "  ".join(f"{k} {fmt(v)}" for k, v in result["metrics"].items()))
    if result["samples"]:
        print("samples: " + ", ".join(fmt(v) for v in result["samples"]))
    print(f"log: {result['logs'][-1]}")
    return 0


def require_at_best(repo: Path, state: State) -> None:
    if head_sha(repo) != state.best_commit or snapshot(repo) != tree_of(repo, state.best_commit):
        raise ARError(f"the working tree must be clean at the best commit {short(state.best_commit)} for this command")


def cmd_recheck(args: argparse.Namespace) -> int:
    require_positive(args.runs, "--runs")
    repo, session, state = load(args, ensure_exclude=True)
    assert state.config is not None
    with Lock(session.dir / "lock"):
        require_at_best(repo, state)
        tree_before = tree_of(repo, state.best_commit)
        runs = args.runs or max(int(state.config["runs"]), 3)
        label = f"recheck-{state.next_run - 1:04d}-" + utcnow().strftime("%H%M%S")
        result = measure(session, state.config, label, runs)
        if snapshot(repo) != tree_before:
            changed = diff_paths(repo, tree_before, snapshot(repo))
            revert_to(repo, state.best_commit)
            raise ARError(
                "the measure command changed the working tree during recheck ("
                + ", ".join(changed[:10])
                + "); it was reverted. Measurements must be side-effect free."
            )
        if not result["ok"]:
            raise ARError(f"recheck failed: {result['reason']}\nfull log: {result['logs'][-1]}")
        previous = state.best_metric
        session.append(
            {
                "type": "recheck",
                "segment": state.config["segment"],
                "commit": state.best_commit,
                "metric": result["metric"],
                "previous": previous,
                "samples": result["samples"],
                "noise": result["noise"],
                "logs": result["logs"],
            }
        )
    name = state.config["metric"]["name"]
    print(f"recheck {name} @ {short(state.best_commit)}: {fmt(result['metric'])} over {runs} runs (recorded best was {fmt(previous)}: {pct(result['metric'], previous)})")
    if result["noise"] is not None:
        print(f"noise (MAD): {fmt(result['noise'])}")
    print("The best metric now uses the rechecked value; later trials must beat it.")
    return 0


def cmd_undo(args: argparse.Namespace) -> int:
    repo, session, state = load(args, ensure_exclude=True)
    assert state.config is not None
    with Lock(session.dir / "lock"):
        require_at_best(repo, state)
        if len(state.stack) < 2:
            raise ARError("nothing to undo: the best commit is the baseline")
        dropped, restored = state.stack[-1], state.stack[-2]
        revert_to(repo, restored.commit)
        session.append(
            {"type": "undo", "segment": state.config["segment"], "commit": dropped.commit, "restored": restored.commit, "reason": args.reason}
        )
    print(f"undid keep {short(dropped.commit)}; best is {short(restored.commit)} again ({fmt(restored.metric)}). Its patch remains in .autoresearch/patches.")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    repo, session, state = load(args, ensure_exclude=True)
    trial = next((e for e in session.read() if e.get("type") == "trial" and int(e["run"]) == args.run), None)
    if trial is None:
        raise ARError(f"no trial #{args.run} in the log")
    patch = session.repo / trial["patch"]
    if not patch.exists():
        raise ARError(f"patch for #{args.run} is missing: {trial['patch']}")
    if not args.force and snapshot(repo) != tree_of(repo, "HEAD"):
        raise ARError("the working tree has uncommitted changes; finish or revert them first (or pass --force to apply on top)")
    applied = git(repo, "apply", "--whitespace=nowarn", str(patch), check=False)
    if applied.returncode != 0:
        applied = git(repo, "apply", "--3way", "--whitespace=nowarn", str(patch), check=False)
    if applied.returncode != 0:
        raise ARError(f"patch #{args.run} no longer applies cleanly:\n{(applied.stderr or applied.stdout).strip()}")
    print(f"applied trial #{args.run} ({trial['status']}: {trial['description']}) to the working tree: {', '.join(trial['files'])}")
    if trial["status"] == "discard":
        print(f"if you retry it because an assumption changed, pass `--revisits {args.run}` to trial and say what changed")
    return 0


def cmd_note(args: argparse.Namespace) -> int:
    repo, session, state = load(args, ensure_exclude=True)
    assert state.config is not None
    run = args.run
    if run is None and state.trials:
        run = state.trials[-1]["run"]
    session.append({"type": "note", "segment": state.config["segment"], "run": run, "text": " ".join(args.text.split())})
    print(f"noted on #{run}" if run else "noted")
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    repo, session, state = load(args, ensure_exclude=True)
    assert state.config is not None
    status, reason = effective(state, session)
    if status != "active":
        print(f"session already {status} ({reason})")
        return 0
    session.append({"type": "stop", "segment": state.config["segment"], "by": "user", "reason": args.reason})
    print(f"session stopped: {args.reason}. Best {fmt(state.best_metric)} @ {short(state.best_commit)}.")
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    require_positive(args.more, "--more")
    require_positive(args.max_iterations, "--max-iterations")
    require_positive(args.budget_minutes, "--budget-minutes")
    require_positive(args.patience, "--patience")
    require_finite(args.target, "--target")

    repo, session, state = load(args, ensure_exclude=True)
    assert state.config is not None
    entry: Dict[str, Any] = {"type": "resume", "segment": state.config["segment"]}
    if args.note:
        entry["note"] = " ".join(args.note.split())
    # Apply --no-limit first so explicit limits on the same command take precedence
    if args.no_limit:
        entry["max_iterations"] = None
        entry["deadline"] = None
        entry["patience"] = None
    if args.more is not None:
        entry["max_iterations"] = len(state.trials) + args.more
    if args.max_iterations is not None:
        entry["max_iterations"] = args.max_iterations
    if args.budget_minutes is not None:
        entry["deadline"] = iso(utcnow() + dt.timedelta(minutes=args.budget_minutes))
    if args.patience is not None:
        entry["patience"] = args.patience
    if args.target is not None:
        entry["target"] = args.target
    if session.stop_file.exists():
        session.stop_file.unlink()
    session.append(entry)
    state = replay(session.read())
    status, reason = effective(state, session)
    if status == "active":
        print("session active again. " + progress_line(state, session))
        if args.note:
            print(f"direction: {entry['note']}")
    else:
        print(f"session is still {status}: {reason}. Raise the limit (--more N, --budget-minutes M, --target X, --patience K, or --no-limit).")
    return 0


def cmd_wait(args: argparse.Namespace) -> int:
    require_non_negative(args.timeout, "--timeout")
    repo = find_repo(args.repo)
    session = Session(repo)
    if not session.pending_pid.exists():
        if session.pending_out.exists():
            print(session.pending_out.read_text(encoding="utf-8", errors="replace").rstrip())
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
    deadline = time.monotonic() + args.timeout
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
        print(session.pending_out.read_text(encoding="utf-8", errors="replace").rstrip())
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


def cmd_report(args: argparse.Namespace) -> int:
    repo, session, state = load(args)
    assert state.config is not None and state.baseline is not None
    ideas = session.ideas.read_text(encoding="utf-8") if session.ideas.exists() else ""
    report = session.dir / "report.html"
    summary = session.dir / "summary.md"
    report.write_text(render_html(state, ideas), encoding="utf-8")
    summary.write_text(render_summary(state, ideas, repo), encoding="utf-8")
    status, _reason = effective(state, session)
    print(
        f"{state.config['metric']['name']}: baseline {fmt(state.baseline['metric'])} -> "
        f"best {fmt(state.best_metric)} ({pct(state.best_metric, state.baseline['metric'])}) | "
        f"{progress_line(state, session)} | state {status}"
    )
    print(f"report: {report}")
    print(f"summary: {summary}")
    return 0


def cmd_relay(args: argparse.Namespace) -> int:
    return run_relay(args, cmd_trial)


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


def main(argv: Optional[List[str]] = None) -> int:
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
