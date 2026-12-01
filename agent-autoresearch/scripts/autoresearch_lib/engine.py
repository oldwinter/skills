"""Core session lifecycle and experiment domain operations for agent-autoresearch.

All mutating operations acquire `Lock(session.dir / "lock")` BEFORE reading
`log.jsonl` so concurrent controller calls never race on stale state.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from autoresearch_lib.common import (
    ARError,
    FAILED,
    Halt,
    SCHEMA,
    SESSION,
    ar_hint,
    decide,
    fmt,
    fmt_cli_number,
    iso,
    minutes_left,
    norm_path,
    parse_asi,
    pct,
    reached,
    require_finite,
    require_non_negative,
    require_positive,
    short,
    slug,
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
    git_bytes,
    head_sha,
    is_ancestor,
    revert_to,
    snapshot,
    tree_of,
)
from autoresearch_lib.report import (
    format_secondary,
    print_trial,
    progress_line,
    render_html,
    render_summary,
)
from autoresearch_lib.runner import (
    IDEAS_TEMPLATE,
    PROGRAM_TEMPLATE,
    detach_trial,
    measure,
    measure_and_guard,
    run_checks,
    run_hooks,
    write_launcher,
)
from autoresearch_lib.state import (
    Lock,
    Session,
    State,
    effective,
    load_session,
    replay,
    stop_condition,
)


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


def _require_on_branch(repo: Path, expected_branch: str) -> None:
    branch = branch_name(repo)
    if branch != expected_branch:
        raise ARError(
            f"the session runs on branch {expected_branch} but HEAD is on {branch or 'a detached HEAD'}; "
            f"switch back with `git switch {expected_branch}`"
        )


def require_at_best(repo: Path, state: State) -> None:
    assert state.config is not None
    _require_on_branch(repo, state.config["branch"])
    if head_sha(repo) != state.best_commit or snapshot(repo) != tree_of(repo, state.best_commit):
        raise ARError(f"the working tree must be clean at the best commit {short(state.best_commit)} for this command")


def _load_locked(repo: Path, session: Session) -> State:
    """Re-read session state inside Lock and require an initialized session."""
    state = replay(session.read())
    if state.config is None or state.baseline is None:
        raise ARError(f"no autoresearch session in {repo}; start one with `init` (see SKILL.md)")
    return state


def trial_message(
    run: int,
    description: str,
    hypothesis: Optional[str],
    result: Dict[str, Any],
    config: Dict[str, Any],
    best: float,
) -> str:
    title = " ".join(description.split())
    lines = [f"autoresearch #{run}: {title[:72]}", ""]
    if hypothesis:
        lines.append(f"Hypothesis: {' '.join(hypothesis.split())}")
    payload = {config["metric"]["name"]: result["metric"], "best_before": best}
    payload.update(result["metrics"])
    lines.append("Result: " + json.dumps(payload, ensure_ascii=False))
    return "\n".join(lines) + "\n"


def init_session(
    *,
    repo_arg: Optional[str] = None,
    goal: Optional[str] = None,
    metric: Optional[str] = None,
    direction: Optional[str] = None,
    unit: Optional[str] = None,
    measure_cmd: Optional[str] = None,
    checks_cmd: Optional[str] = None,
    no_checks: bool = False,
    scope: Optional[List[str]] = None,
    protect: Optional[List[str]] = None,
    target: Optional[float] = None,
    max_iterations: Optional[int] = None,
    budget_minutes: Optional[float] = None,
    patience: Optional[int] = None,
    runs: Optional[int] = None,
    min_delta: Optional[float] = None,
    min_rel: Optional[float] = None,
    timeout: Optional[float] = None,
    checks_timeout: Optional[float] = None,
    branch_arg: Optional[str] = None,
    tag: Optional[str] = None,
    rebaseline: bool = False,
    fresh: bool = False,
) -> int:
    require_positive(timeout, "--timeout")
    require_positive(checks_timeout, "--checks-timeout")
    require_positive(budget_minutes, "--budget-minutes")
    require_positive(max_iterations, "--max-iterations")
    require_positive(patience, "--patience")
    require_positive(runs, "--runs")
    require_non_negative(min_delta, "--min-delta")
    require_non_negative(min_rel, "--min-rel")
    require_finite(target, "--target")
    if rebaseline and fresh:
        raise ARError("pass either --rebaseline or --fresh, not both")

    repo = find_repo(repo_arg)
    session = Session(repo)
    if git(repo, "ls-files", "--", SESSION).stdout.strip():
        raise ARError(f"{SESSION}/ is tracked by git; untrack it (git rm -r --cached {SESSION}) and commit first")
    ensure_excluded(repo)
    session.dir.mkdir(parents=True, exist_ok=True)

    with Lock(session.dir / "lock"):
        previous = replay(session.read())
        has_session = previous.config is not None and previous.baseline is not None
        if has_session and not (rebaseline or fresh):
            raise ARError(
                "a session already exists here (see `status`). Use `resume` to continue it, "
                "`init --rebaseline` to change the measurement on this branch, or `init --fresh` to archive it."
            )
        if rebaseline and not has_session:
            raise ARError("--rebaseline needs an existing session; run init without it")

        head = head_sha(repo)
        tree = snapshot(repo)
        if tree != tree_of(repo, "HEAD"):
            dirty = diff_paths(repo, "HEAD", tree)
            listed = ", ".join(dirty[:15]) + (" ..." if len(dirty) > 15 else "")
            raise ARError(f"uncommitted changes: {listed}. Commit or stash them so the baseline is reproducible.")

        if rebaseline:
            assert previous.config is not None
            base = {k: v for k, v in previous.config.items() if k not in ("type", "time", "segment", "budget_minutes")}
            _require_on_branch(repo, base["branch"])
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
                for flag, value in (("--goal", goal), ("--metric", metric), ("--measure", measure_cmd))
                if not value
            ]
            if missing:
                raise ARError("init needs " + ", ".join(missing))
            assert goal is not None and metric is not None
            config = {
                "schema": SCHEMA,
                "goal": " ".join(goal.split()),
                "metric": {"name": metric, "unit": "", "direction": "lower"},
            }
            segment = 0 if fresh else (int(previous.config["segment"]) + 1 if previous.config else 0)

        metric_cfg = dict(config["metric"])
        if metric:
            metric_cfg["name"] = metric
        if unit is not None:
            metric_cfg["unit"] = unit
        if direction:
            metric_cfg["direction"] = direction
        elif not rebaseline:
            raise ARError("init needs --direction lower|higher")
        config["metric"] = metric_cfg
        if goal:
            config["goal"] = " ".join(goal.split())
        overrides = {
            "measure": measure_cmd,
            "checks": checks_cmd,
            "timeout": timeout,
            "checks_timeout": checks_timeout,
            "runs": runs,
            "min_delta": min_delta,
            "min_rel": min_rel,
            "target": target,
            "max_iterations": max_iterations,
            "patience": patience,
        }
        for key, value in overrides.items():
            if value is not None:
                config[key] = value
        if no_checks:
            config["checks"] = None
        if scope:
            config["scope"] = [norm_path(repo, p) for p in scope]
        if protect:
            config["protect"] = [norm_path(repo, p) for p in protect]
        config.setdefault("scope", ["."])
        config.setdefault("protect", [])
        config.setdefault("checks", None)
        config.setdefault("timeout", 600)
        config.setdefault("runs", 1)
        config.setdefault("min_delta", 0.0)
        if budget_minutes is not None:
            config["deadline"] = iso(utcnow() + dt.timedelta(minutes=budget_minutes))
            config["budget_minutes"] = budget_minutes
        if int(config["runs"]) < 1:
            raise ARError("--runs must be at least 1")
        if "." in config["protect"]:
            raise ARError("protected path '.' covers the entire repository; protect specific files or subdirectories")
        overlap = [p for p in config["scope"] if p != "." and within(p, config["protect"])]
        if overlap:
            raise ARError(f"scope paths are inside protected paths: {', '.join(overlap)}")

        # Measure baseline & checks BEFORE archiving a prior session on --fresh,
        # so a failing baseline never wipes out the existing session.
        staging_logs = session.logs if not (fresh and has_session) else (session.dir / ".fresh-logs")
        if staging_logs != session.logs and staging_logs.exists():
            shutil.rmtree(staging_logs, ignore_errors=True)
        staging_logs.mkdir(parents=True, exist_ok=True)
        orig_logs = session.logs
        session.logs = staging_logs
        try:
            label = f"seg{segment}-baseline"
            result = measure_and_guard(
                session,
                config,
                label,
                int(config["runs"]),
                tree,
                probe=runs is None and not rebaseline,
            )
            if result.get("side_effect"):
                revert_to(repo, head)
                dirty = result.get("dirty_paths") or []
                raise ARError(
                    "the measure command changed the working tree (" + ", ".join(dirty[:10]) + "); it was reverted. "
                    "Write outputs to git-ignored paths or $AUTORESEARCH_DIR, then retry."
                )
            if not result["ok"]:
                raise ARError(
                    f"baseline measurement failed: {result['reason']}\n{result['tail']}\n"
                    f"full log: {result['logs'][-1]}\nFix the measure command, then run init again."
                )
            checks = None
            if config.get("checks"):
                checks = run_checks(session, config, label, tree_before=tree)
                if checks.get("side_effect"):
                    revert_to(repo, head)
                if not checks["ok"]:
                    if checks.get("side_effect") and str(checks.get("reason", "")).startswith("checks changed files"):
                        raise ARError(
                            f"the {checks['reason']}; it was reverted. Make checks side-effect free."
                        )
                    extra = " Working-tree changes made by checks were reverted." if checks.get("side_effect") else ""
                    raise ARError(
                        f"checks fail on the unmodified baseline ({checks['reason']}):{extra}\n{checks['tail']}\n"
                        f"full log: {checks['log']}\nFix them or choose different checks before starting."
                    )

            if rebaseline:
                branch = config["branch"]
            elif branch_arg == "current":
                branch = branch_name(repo)
                if not branch:
                    raise ARError("HEAD is detached; pass --branch NAME to create a session branch")
            else:
                stamp = utcnow().astimezone().strftime("%Y%m%d-%H%M")
                branch = branch_arg or f"autoresearch/{slug(tag or metric_cfg['name'])}-{stamp}"
                if git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode == 0:
                    raise ARError(f"branch {branch} already exists; pass --branch with a new name or --branch current")
                git(repo, "checkout", "-q", "-b", branch)
        finally:
            session.logs = orig_logs

        if fresh and has_session:
            _archive_prior_session(session, skip_names={"archive", "lock", ".fresh-logs"})
            session.logs.mkdir(parents=True, exist_ok=True)
            session.patches.mkdir(parents=True, exist_ok=True)
            for log_file in sorted(staging_logs.iterdir()):
                shutil.move(str(log_file), str(session.logs / log_file.name))
            shutil.rmtree(staging_logs, ignore_errors=True)
            result["logs"] = [p.replace("/.fresh-logs/", "/logs/") for p in result["logs"]]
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
        if config.get("target") is not None and reached(result["metric"], float(config["target"]), metric_cfg["direction"]):
            session.append({"type": "stop", "segment": segment, "by": "target", "reason": "baseline already meets the target"})

        write_launcher(session)
        ar = ar_hint(session.rel(session.launcher))
        if not session.program.exists():
            session.program.write_text(
                PROGRAM_TEMPLATE.format(
                    goal=config["goal"],
                    ar=ar,
                    metric=metric_cfg["name"],
                    unit=f" ({metric_cfg['unit']})" if metric_cfg.get("unit") else "",
                    direction=metric_cfg["direction"],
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
        final_state = replay(session.read())

    ar = ar_hint(session.rel(session.launcher))
    unit_suffix = f" {metric_cfg['unit']}" if metric_cfg.get("unit") else ""
    word = "Rebaselined" if rebaseline else "Initialized"
    print(f"{word} autoresearch segment {segment} on branch {config['branch']} (base {short(head)}).")
    print(f"Baseline {metric_cfg['name']} = {fmt(result['metric'])}{unit_suffix}  ({metric_cfg['direction']} is better; {result['duration']:.1f}s)")
    if result["metrics"]:
        print("Secondary: " + format_secondary(result["metrics"]))
    if result["samples"]:
        spread = result["noise"] or 0.0
        share = spread / abs(result["metric"]) * 100 if result["metric"] else 0.0
        print(f"Noise: {len(result['samples'])} runs, MAD {fmt(spread)} ({share:.2f}% of median)")
        if share > 0.5 and int(config["runs"]) == 1:
            print(
                f"  The metric is noisy. Consider `{ar} init --rebaseline --runs 5 "
                f"--min-delta {fmt_cli_number(2 * spread)}` so noise cannot pass as progress."
            )
    if checks:
        print(f"Checks pass ({checks['seconds']}s).")
    print(f"Scope: {', '.join(config['scope'])}   Protected: {', '.join(config['protect']) or 'none'}")
    limits = []
    if config.get("max_iterations"):
        limits.append(f"{config['max_iterations']} trials")
    if config.get("deadline"):
        if config.get("budget_minutes") is not None:
            limits.append(f"{config['budget_minutes']:g} min")
        else:
            left = minutes_left(config["deadline"])
            limits.append(f"{max(left or 0.0, 0.0):.0f} min left")
    if config.get("target") is not None:
        limits.append(f"target {fmt(config['target'])}")
    if config.get("patience"):
        limits.append(f"patience {config['patience']}")
    print(f"Limits: {', '.join(limits) or 'none (runs until stopped)'}")
    print(f"Session files: {SESSION}/ (git-ignored via .git/info/exclude). Controller: {session.rel(session.launcher)}")
    status, reason = effective(final_state, session)
    if status != "active":
        print(f"Session is {status}: {reason}.")
    else:
        print(
            "Next: complete .autoresearch/program.md (Constraints, Strategy notes), then loop: "
            f'edit -> `{ar} trial --description "..."` -> repeat until the controller says stop.'
        )
    return 0


def run_trial(
    *,
    repo_arg: Optional[str] = None,
    description: str,
    hypothesis: Optional[str] = None,
    asi: Optional[List[str]] = None,
    simplification: bool = False,
    revisits: Optional[int] = None,
    detach: bool = False,
) -> int:
    # Validate --asi and --revisits BEFORE acquiring locks or running a long measurement
    parsed_asi = parse_asi(asi) or None
    if revisits is not None:
        require_positive(revisits, "--revisits")

    repo = find_repo(repo_arg)
    session = Session(repo)
    ensure_excluded(repo)

    if detach:
        with Lock(session.dir / "lock"):
            state = _load_locked(repo, session)
            status, reason = effective(state, session)
            if status != "active":
                raise Halt(
                    f"session is {status}: {reason}. Stop experimenting and report (`ar report`), or `ar resume` to continue."
                )
            return detach_trial(
                session,
                description=description,
                hypothesis=hypothesis,
                asi=asi,
                simplification=simplification,
                revisits=revisits,
            )

    with Lock(session.dir / "lock"):
        state = _load_locked(repo, session)
        status, reason = effective(state, session)
        if status != "active":
            raise Halt(
                f"session is {status}: {reason}. Stop experimenting and report (`ar report`), or `ar resume` to continue."
            )
        assert state.config is not None
        config = state.config
        _require_on_branch(repo, config["branch"])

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
            raise ARError(
                "no changes to evaluate: edit files in scope first (trials compare the working tree to the best commit)"
            )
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
        patch_path.write_bytes(git_bytes(repo, "diff", "--binary", best, tree))

        result = measure_and_guard(session, config, label, int(config["runs"]), tree)
        entry: Dict[str, Any] = {
            "type": "trial",
            "segment": config["segment"],
            "run": run,
            "description": " ".join(description.split()),
            "hypothesis": " ".join(hypothesis.split()) if hypothesis else None,
            "asi": parsed_asi,
            "files": changed,
            "patch": session.rel(patch_path),
            "parent": best,
            "best_before": best_metric,
        }
        if simplification:
            entry["simplification"] = True
        if revisits:
            entry["revisits"] = revisits
        if folded:
            entry["folded_commits"] = folded
        verdict = None
        if not result["ok"]:
            status_val = result["status"]
        else:
            verdict = decide(result["metric"], best_metric, config, simplification)
            status_val = "discard"
            if verdict != "worse":
                status_val = "keep"
                if config.get("checks"):
                    checks = run_checks(session, config, label, tree_before=tree)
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
                repo,
                tree,
                best,
                head,
                config["branch"],
                trial_message(run, description, hypothesis, result, config, best_metric),
            )
        else:
            revert_to(repo, best)
            entry["commit"] = None
        session.append(entry)
        state = replay(session.read())
        cond = stop_condition(state, session)
        if cond is not None:
            by, stop_reason = cond
            session.append({"type": "stop", "segment": config["segment"], "by": by, "reason": stop_reason})
            state = replay(session.read())
    print_trial(session, state, entry, result)
    run_hooks(session, state, entry)
    return 0


def measure_once(*, repo_arg: Optional[str] = None, runs: Optional[int] = None) -> int:
    require_positive(runs, "--runs")
    _repo, session, state = load_session(repo_arg)
    assert state.config is not None
    config = dict(state.config)
    label = "explore-" + utcnow().strftime("%Y%m%dT%H%M%S")
    result = measure(session, config, label, runs or int(config["runs"]))
    name = config["metric"]["name"]
    if not result["ok"]:
        print(f"measure failed: {result['reason']}\n{result['tail']}\nfull log: {result['logs'][-1]}")
        return 1
    print(
        f"{name} {fmt(result['metric'])} (best {fmt(state.best_metric)}: {pct(result['metric'], state.best_metric)}) "
        "[not recorded; only `trial` records]"
    )
    if result["metrics"]:
        print("secondary: " + format_secondary(result["metrics"]))
    if result["samples"]:
        print("samples: " + ", ".join(fmt(v) for v in result["samples"]))
    print(f"log: {result['logs'][-1]}")
    return 0


def recheck_best(*, repo_arg: Optional[str] = None, runs: Optional[int] = None) -> int:
    require_positive(runs, "--runs")
    repo = find_repo(repo_arg)
    session = Session(repo)
    ensure_excluded(repo)
    with Lock(session.dir / "lock"):
        state = _load_locked(repo, session)
        assert state.config is not None
        require_at_best(repo, state)
        tree_before = tree_of(repo, state.best_commit)
        run_count = runs or max(int(state.config["runs"]), 3)
        label = f"recheck-{state.next_run - 1:04d}-" + utcnow().strftime("%H%M%S")
        result = measure_and_guard(session, state.config, label, run_count, tree_before)
        if result.get("side_effect"):
            revert_to(repo, state.best_commit)
            dirty = result.get("dirty_paths") or []
            raise ARError(
                "the measure command changed the working tree during recheck ("
                + ", ".join(dirty[:10])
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
        best_commit = state.best_commit
    print(
        f"recheck {name} @ {short(best_commit)}: {fmt(result['metric'])} over {run_count} runs "
        f"(recorded best was {fmt(previous)}: {pct(result['metric'], previous)})"
    )
    if result["noise"] is not None:
        print(f"noise (MAD): {fmt(result['noise'])}")
    print("The best metric now uses the rechecked value; later trials must beat it.")
    return 0


def undo_best(*, repo_arg: Optional[str] = None, reason: str) -> int:
    repo = find_repo(repo_arg)
    session = Session(repo)
    ensure_excluded(repo)
    with Lock(session.dir / "lock"):
        state = _load_locked(repo, session)
        assert state.config is not None
        require_at_best(repo, state)
        if len(state.stack) < 2:
            raise ARError("nothing to undo: the best commit is the baseline")
        dropped, restored = state.stack[-1], state.stack[-2]
        revert_to(repo, restored.commit)
        session.append(
            {
                "type": "undo",
                "segment": state.config["segment"],
                "commit": dropped.commit,
                "restored": restored.commit,
                "reason": reason,
            }
        )
    print(
        f"undid keep {short(dropped.commit)}; best is {short(restored.commit)} again ({fmt(restored.metric)}). "
        "Its patch remains in .autoresearch/patches."
    )
    return 0


def restore_trial(*, repo_arg: Optional[str] = None, run: int, force: bool = False) -> int:
    require_positive(run, "run")
    repo = find_repo(repo_arg)
    session = Session(repo)
    ensure_excluded(repo)
    with Lock(session.dir / "lock"):
        entries = session.read()
        state = replay(entries)
        if state.config is None or state.baseline is None:
            raise ARError(f"no autoresearch session in {repo}; start one with `init` (see SKILL.md)")
        _require_on_branch(repo, state.config["branch"])
        trial = next((e for e in entries if e.get("type") == "trial" and int(e["run"]) == run), None)
        if trial is None:
            raise ARError(f"no trial #{run} in the log")
        patch = session.repo / trial["patch"]
        if not patch.exists():
            raise ARError(f"patch for #{run} is missing: {trial['patch']}")
        head = head_sha(repo)
        started_clean = snapshot(repo) == tree_of(repo, "HEAD")
        if not force and not started_clean:
            raise ARError(
                "the working tree has uncommitted changes; finish or revert them first (or pass --force to apply on top)"
            )
        applied = git(repo, "apply", "--whitespace=nowarn", str(patch), check=False)
        if applied.returncode != 0:
            applied = git(repo, "apply", "--3way", "--whitespace=nowarn", str(patch), check=False)
            if applied.returncode != 0:
                detail = (applied.stderr or applied.stdout).strip()
                if started_clean:
                    # Clean up conflict markers and unmerged index entries left by failed --3way
                    revert_to(repo, head)
                raise ARError(f"patch #{run} no longer applies cleanly:\n{detail}")
    print(f"applied trial #{run} ({trial['status']}: {trial['description']}) to the working tree: {', '.join(trial['files'])}")
    if trial["status"] == "discard":
        print(f"if you retry it because an assumption changed, pass `--revisits {run}` to trial and say what changed")
    return 0


def add_note(*, repo_arg: Optional[str] = None, text: str, run: Optional[int] = None) -> int:
    if run is not None:
        require_positive(run, "--run")
    repo = find_repo(repo_arg)
    session = Session(repo)
    ensure_excluded(repo)
    with Lock(session.dir / "lock"):
        entries = session.read()
        state = replay(entries)
        if state.config is None or state.baseline is None:
            raise ARError(f"no autoresearch session in {repo}; start one with `init` (see SKILL.md)")
        target_run = run
        if target_run is not None:
            known_runs = {int(e["run"]) for e in entries if e.get("type") == "trial"}
            if target_run not in known_runs:
                raise ARError(f"no trial #{target_run} in the log")
        elif state.trials:
            target_run = state.trials[-1]["run"]
        session.append(
            {
                "type": "note",
                "segment": state.config["segment"],
                "run": target_run,
                "text": " ".join(text.split()),
            }
        )
    print(f"noted on #{target_run}" if target_run else "noted")
    return 0


def stop_session(*, repo_arg: Optional[str] = None, reason: str = "stopped by request") -> int:
    repo = find_repo(repo_arg)
    session = Session(repo)
    ensure_excluded(repo)
    with Lock(session.dir / "lock"):
        state = _load_locked(repo, session)
        assert state.config is not None
        status, cur_reason = effective(state, session)
        if status != "active":
            print(f"session already {status} ({cur_reason})")
            return 0
        session.append({"type": "stop", "segment": state.config["segment"], "by": "user", "reason": reason})
        best_metric, best_commit = state.best_metric, state.best_commit
    print(f"session stopped: {reason}. Best {fmt(best_metric)} @ {short(best_commit)}.")
    return 0


def resume_session(
    *,
    repo_arg: Optional[str] = None,
    more: Optional[int] = None,
    max_iterations: Optional[int] = None,
    budget_minutes: Optional[float] = None,
    patience: Optional[int] = None,
    target: Optional[float] = None,
    no_limit: bool = False,
    note: Optional[str] = None,
) -> int:
    require_positive(more, "--more")
    require_positive(max_iterations, "--max-iterations")
    require_positive(budget_minutes, "--budget-minutes")
    require_positive(patience, "--patience")
    require_finite(target, "--target")

    repo = find_repo(repo_arg)
    session = Session(repo)
    ensure_excluded(repo)
    with Lock(session.dir / "lock"):
        state = _load_locked(repo, session)
        assert state.config is not None
        entry: Dict[str, Any] = {"type": "resume", "segment": state.config["segment"]}
        if note:
            entry["note"] = " ".join(note.split())
        # Apply --no-limit first so explicit limits on the same command take precedence
        if no_limit:
            entry["max_iterations"] = None
            entry["deadline"] = None
            entry["patience"] = None
        if more is not None:
            entry["max_iterations"] = len(state.trials) + more
        if max_iterations is not None:
            entry["max_iterations"] = max_iterations
        if budget_minutes is not None:
            entry["deadline"] = iso(utcnow() + dt.timedelta(minutes=budget_minutes))
        if patience is not None:
            entry["patience"] = patience
        if target is not None:
            entry["target"] = target
        if session.stop_file.exists():
            session.stop_file.unlink()
        session.append(entry)
        state = replay(session.read())
        status, reason = effective(state, session)
    if status == "active":
        print("session active again. " + progress_line(state, session))
        if note:
            print(f"direction: {entry['note']}")
    else:
        print(
            f"session is still {status}: {reason}. "
            "Raise the limit (--more N, --budget-minutes M, --target X, --patience K, or --no-limit)."
        )
    return 0


def generate_report(*, repo_arg: Optional[str] = None) -> int:
    _repo, session, state = load_session(repo_arg)
    assert state.config is not None and state.baseline is not None
    ideas = session.ideas.read_text(encoding="utf-8") if session.ideas.exists() else ""
    report = session.dir / "report.html"
    summary = session.dir / "summary.md"
    report.write_text(render_html(state, ideas), encoding="utf-8")
    summary.write_text(render_summary(state, ideas), encoding="utf-8")
    status, _reason = effective(state, session)
    print(
        f"{state.config['metric']['name']}: baseline {fmt(state.baseline['metric'])} -> "
        f"best {fmt(state.best_metric)} ({pct(state.best_metric, state.baseline['metric'])}) | "
        f"{progress_line(state, session)} | state {status}"
    )
    print(f"report: {report}")
    print(f"summary: {summary}")
    return 0
