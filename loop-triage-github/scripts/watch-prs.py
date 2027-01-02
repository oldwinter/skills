#!/usr/bin/env python3
"""Print one line per event on the pull requests the GitHub triage loop follows.

Wake-the-loop contract
----------------------
Run this under whatever the harness uses to watch a long-running command: a
background job, a log watcher, cron, Task Scheduler, or a systemd unit. **Each
stdout line is a wake-up.** Every event line is printed with ``flush=True`` the
moment it is seen, so a harness that reads this process's stream can start a
triage tick right away instead of waiting for the next scheduled one. Nothing
else is ever printed. The process runs until it is stopped; ``--once`` does a
single pass and exits, which is what tests and manual runs use.

What is watched
---------------
The watch list is re-read from ``<state>/watch.json`` on every pass, so a tick
that opens or closes a PR changes what is watched without restarting the
watcher: ``[{"repo": "owner/name", "number": 123}]``. What was already reported
is kept in ``<state>/watch-seen.json``, so a re-armed watcher neither repeats
events nor misses the ones that happened while it was down. The first time a PR
is seen, its current checks, reviews and comments are recorded without being
reported: the tick that put it on the list already knows about them.

Trust boundary
--------------
Only PRs authored by the account it runs as are read. Any other PR on the list
is reported as ``SKIPPED_NOT_OWNER`` and nothing else about it is requested: no
diff, files, commits, check runs, reviews or comments. A commit by anyone else
on a followed PR is reported as ``FOREIGN_COMMIT``, which stops further polling
of that PR. Each review and comment is tagged ``trusted`` when its author is in
the trusted-login set (CLI ``--trusted-login``, else ``WATCH_TRUSTED_LOGINS``,
else ``.loop/config.json`` ``trustedLogins``, else ``coderabbitai[bot]``) and
``untrusted`` otherwise; the owner's own reviews and comments are not reported
at all. The text of a review or comment is never printed, only its author, kind
and location: the watcher reads GitHub, it does not interpret it.

Owner login
-----------
The owner is ``gh api user --jq .login``. If it cannot be read, the watcher
prints ``WATCH_ERROR`` and exits 1 rather than mislabelling every PR as foreign.

Testability
-----------
Every ``gh`` call goes through the single module-level ``RUNNER``, so tests
drive the whole event logic with a fake and never need ``gh`` or the network.

State directory
---------------
``--state DIR`` wins; then the ``stateDir`` of the nearest ``.loop/config.json``
at or above the working directory (relative paths resolve against that repo
root); then ``$LOOP_STATE``. No state path, repo, owner or interval is hardcoded.

Usage
-----
    watch-prs.py [--state DIR] [--once] [--interval SECONDS]
                 [--trusted-login LOGIN] [--status-context CONTEXT]

Exit codes: 0 one pass done (``--once``), 1 the owner login or state files could
not be read, 2 bad configuration, interval, or no state directory could be resolved.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

MAX_COMMIT_PAGES = 25
GREEN_CONCLUSIONS = frozenset({"success"})

_KIT_SCRIPTS = Path(__file__).resolve().parents[2] / "loop-kit" / "scripts"
if _KIT_SCRIPTS.is_dir() and str(_KIT_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_KIT_SCRIPTS))

try:
    import loop_common
except ImportError as _import_err:  # pragma: no cover - defensive when loop-kit is missing
    print(
        f"WATCH_ERROR missing sibling loop-kit runtime ({_KIT_SCRIPTS}): {_import_err}",
        flush=True,
    )
    raise SystemExit(2) from None

DEFAULT_INTERVAL = 60.0
# A failing PR is re-reported at most this often, so a broken endpoint cannot
# flood the stream with identical errors.
ERROR_REPORT_SECONDS = 600.0
# Conclusions that are not a pass. ``skipped`` is deliberately absent: a skipped
# job counts as not run, and it is reported separately.
RED = frozenset(
    {"failure", "cancelled", "timed_out", "action_required", "startup_failure", "stale"}
)
DEFAULT_TRUSTED_LOGINS = loop_common.DEFAULT_TRUSTED_LOGINS
# Review bots report a commit status, not a check run, so their "done" signal is
# read from the commit status contexts.
DEFAULT_STATUS_CONTEXTS = ("CodeRabbit",)


class GhError(RuntimeError):
    """A ``gh`` call failed, or returned something that cannot be used."""


StateError = loop_common.LoopFileError


def default_runner(argv: list[str]) -> Any:
    """Run ``gh <argv>`` and return a CompletedProcess-like object."""
    try:
        return subprocess.run(
            ["gh", *argv],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise GhError(f"gh {' '.join(argv)}: {exc}") from exc


#: The one injectable seam: tests replace this with a fake.
RUNNER: Callable[[list[str]], Any] = default_runner


def _one_line(text: object, limit: int = 200) -> str:
    cleaned = " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split())
    return cleaned[:limit]


def first_line(text: str | None) -> str:
    lines = (text or "").strip().splitlines()
    return _one_line(lines[0] if lines else "no output", limit=200)


def gh_json(path: str, jq: str | None = None) -> Any:
    """One ``gh api`` call, parsed as JSON."""
    argv = ["api", path] + (["--jq", jq] if jq else [])
    out = RUNNER(argv)
    if out.returncode != 0:
        raise GhError(f"gh api {path}: {first_line(out.stderr)}")
    text = (out.stdout or "").strip()
    if jq:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise GhError(f"gh api {path}: unreadable JSON ({exc})") from exc


def emit(line: str) -> None:
    """Print one event line and flush it: this is the wake-up signal."""
    print(line, flush=True)


def load_json(path: Path, default: Any) -> Any:
    """Read a state file. Missing means ``default``; unreadable/corrupt means StateError."""
    return loop_common.read_json_strict(path, default)


def save_json(path: Path, data: Any) -> None:
    """Write JSON atomically via loop_common."""
    loop_common.write_json(path, data)


def _reconfigure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _expect_dict(payload: Any, label: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise GhError(f"{label}: expected JSON object, got {type(payload).__name__}")
    return payload


def _expect_list(payload: Any, label: str) -> list[Any]:
    if not isinstance(payload, list):
        raise GhError(f"{label}: expected JSON array, got {type(payload).__name__}")
    return payload


def _expect_list_field(obj: dict[str, Any], field: str, label: str) -> list[Any]:
    if field not in obj or not isinstance(obj[field], list):
        msg = obj.get("message") or obj.get("error")
        if isinstance(msg, str) and msg.strip():
            raise GhError(f"{label}: {msg.strip()}")
        got = "missing" if field not in obj else type(obj[field]).__name__
        raise GhError(f"{label}: expected JSON array at {field!r}, got {got}")
    return obj[field]


def check(
    repo: str,
    number: Any,
    me: str,
    seen: dict[str, Any],
    trusted: tuple[str, ...],
    contexts: tuple[str, ...],
) -> bool:
    """One pass over one watched PR. Returns False when the PR is not followed."""
    key = f"{repo}#{number}"
    state = seen.setdefault(key, {"ids": [], "done": []})
    first = not state.get("init")
    ids = set(state.get("ids", []))
    done = set(state.get("done", []))

    def remember() -> None:
        state.update(ids=sorted(ids), done=sorted(done), init=True)

    pr = _expect_dict(gh_json(f"repos/{repo}/pulls/{number}"), f"pulls/{number}")
    user_obj = pr.get("user")
    author = (user_obj.get("login") if isinstance(user_obj, dict) else None) or "?"
    if author != me:
        if "not-owner" not in done:
            done.add("not-owner")
            emit(f"SKIPPED_NOT_OWNER {key} by {author}")
        remember()
        return False

    head_obj = pr.get("head")
    head = (head_obj.get("sha") if isinstance(head_obj, dict) else None) or ""
    has_foreign_commit = False
    commits_payload: list[dict[str, Any]] = []
    for page in range(1, MAX_COMMIT_PAGES + 1):
        batch = _expect_list(
            gh_json(f"repos/{repo}/pulls/{number}/commits?per_page=100&page={page}"),
            f"pulls/{number}/commits",
        )
        for commit in batch:
            if not isinstance(commit, dict):
                raise GhError(
                    f"pulls/{number}/commits: expected commit object, got {type(commit).__name__}"
                )
            commits_payload.append(commit)
        if len(batch) < 100:
            break
    declared_commits = pr.get("commits")
    if isinstance(declared_commits, int) and declared_commits > len(commits_payload):
        raise GhError(
            f"pulls/{number}/commits: incomplete commit list ({len(commits_payload)} < {declared_commits})"
        )
    for commit in commits_payload:
        sha = str(commit.get("sha") or "")
        author_obj = commit.get("author")
        # Trust boundary: verify ownership strictly by GitHub API login, never by git author text.
        login = author_obj.get("login") if isinstance(author_obj, dict) else None
        if login != me:
            has_foreign_commit = True
            commit_meta = commit.get("commit")
            meta_author = commit_meta.get("author") if isinstance(commit_meta, dict) else None
            who = (
                login
                or (meta_author.get("name") if isinstance(meta_author, dict) else None)
                or "?"
            )
            if f"foreign:{sha}" not in done:
                done.add(f"foreign:{sha}")
                emit(f"FOREIGN_COMMIT {key} {sha[:9]} by {_one_line(who, 80)}")
    if has_foreign_commit:
        # Trust boundary: a foreign commit stops all further polling/work on this PR.
        remember()
        return False

    if pr.get("state") != "open":
        if "closed" not in done:
            done.add("closed")
            emit(f"CLOSED {key} merged={str(bool(pr.get('merged'))).lower()}")
        remember()
        return False

    if head:
        checks_obj = _expect_dict(
            gh_json(f"repos/{repo}/commits/{head}/check-runs?per_page=100"),
            f"commits/{head[:9]}/check-runs",
        )
        raw_runs = _expect_list_field(checks_obj, "check_runs", f"commits/{head[:9]}/check-runs")
        runs: list[dict[str, Any]] = []
        for run in raw_runs:
            if not isinstance(run, dict):
                raise GhError(
                    f"commits/{head[:9]}/check-runs: expected check_run object, got {type(run).__name__}"
                )
            runs.append(run)
        if runs and all(r.get("status") == "completed" for r in runs):
            snapshot = sorted(
                (str(r.get("id") or ""), str(r.get("name") or ""), str(r.get("conclusion") or ""))
                for r in runs
            )
            sig = hashlib.sha256(json.dumps(snapshot).encode("utf-8")).hexdigest()[:12]
            ci_key = f"ci:{head}:{sig}"
            if ci_key not in done:
                done.add(ci_key)
                failing = sorted(r.get("name") or "?" for r in runs if r.get("conclusion") in RED)
                skipped = sorted(r.get("name") or "?" for r in runs if r.get("conclusion") == "skipped")
                passed = any(r.get("conclusion") in GREEN_CONCLUSIONS for r in runs)
                if failing:
                    result = "red " + ",".join(failing)
                elif passed:
                    result = "green"
                elif len(skipped) == len(runs):
                    result = "skipped"
                else:
                    result = "neutral"
                extra = f" skipped={','.join(skipped)}" if skipped and result != "skipped" else ""
                if not first:
                    emit(f"CI_DONE {key} head={head[:9]} {result}{extra}")

        status_obj = _expect_dict(
            gh_json(f"repos/{repo}/commits/{head}/status"),
            f"commits/{head[:9]}/status",
        )
        raw_statuses = _expect_list_field(status_obj, "statuses", f"commits/{head[:9]}/status")
        statuses: list[dict[str, Any]] = []
        for item in raw_statuses:
            if not isinstance(item, dict):
                raise GhError(
                    f"commits/{head[:9]}/status: expected status object, got {type(item).__name__}"
                )
            statuses.append(item)
        for status in statuses:
            ctx = status.get("context")
            if ctx not in contexts:
                continue
            status_key = f"cr:{ctx}:{head}"
            # Keep backward compatibility with legacy single-context key when only one context is active.
            legacy_key = f"cr:{head}" if len(contexts) == 1 else None
            if status.get("state") == "pending" or status_key in done or (legacy_key and legacy_key in done):
                continue
            done.add(status_key)
            if not first:
                description = _one_line(status.get("description"), limit=80)
                emit(f"CODERABBIT_DONE {key} head={head[:9]} {status.get('state')}: {description}")

    items: list[tuple[str, dict[str, Any]]] = []
    for kind, endpoint, label in (
        ("REVIEW", f"repos/{repo}/pulls/{number}/reviews?per_page=100", f"pulls/{number}/reviews"),
        ("REVIEW_COMMENT", f"repos/{repo}/pulls/{number}/comments?per_page=100", f"pulls/{number}/comments"),
        ("COMMENT", f"repos/{repo}/issues/{number}/comments?per_page=100", f"issues/{number}/comments"),
    ):
        for entry in _expect_list(gh_json(endpoint), label):
            if not isinstance(entry, dict):
                raise GhError(f"{label}: expected object, got {type(entry).__name__}")
            items.append((kind, entry))
    for kind, item in items:
        item_id = f"{kind}:{item.get('id')}"
        if item_id in ids:
            continue
        ids.add(item_id)
        user = item.get("user")
        who = (user.get("login") if isinstance(user, dict) else None) or "?"
        if first or who == me:
            continue
        tag = "trusted" if who in trusted else "untrusted"
        suffix = ""
        if kind == "REVIEW":
            suffix = f" {item.get('state')}"
        elif kind == "REVIEW_COMMENT":
            suffix = f" {item.get('path')}"
        emit(f"{kind} {key} {tag} by {who}{suffix}")

    remember()
    return True


def resolve_state(explicit: str | None, cwd: Path) -> Path | None:
    """--state, then the nearest .loop/config.json stateDir, then $LOOP_STATE."""
    return loop_common.resolve_state_dir(explicit, cwd, walk_parents=True)


def resolve_trusted_logins(explicit: list[str] | None, cwd: Path) -> tuple[str, ...]:
    """--trusted-login, then $WATCH_TRUSTED_LOGINS, then .loop/config.json trustedLogins, else default."""
    if explicit:
        return tuple(explicit)
    env_raw = os.environ.get("WATCH_TRUSTED_LOGINS") or ""
    env_list = tuple(login.strip() for login in env_raw.split(",") if login.strip())
    if env_list:
        return env_list
    found = loop_common.find_config(cwd, walk_parents=True)
    if found is not None:
        _, data = found
        configured = data.get("trustedLogins")
        if isinstance(configured, list):
            return tuple(str(item).strip() for item in configured if isinstance(item, str) and item.strip())
    return DEFAULT_TRUSTED_LOGINS


def _parse_interval(cli_interval: float | None) -> float:
    if cli_interval is not None:
        val = cli_interval
    else:
        raw_env = os.environ.get("WATCH_INTERVAL")
        if raw_env:
            try:
                val = float(raw_env)
            except ValueError as exc:
                raise ValueError(f"invalid WATCH_INTERVAL {raw_env!r}: must be a positive number") from exc
        else:
            val = DEFAULT_INTERVAL
    if not math.isfinite(val) or val <= 0:
        raise ValueError(f"interval must be a positive finite number (got {val})")
    return val


def main(argv: list[str] | None = None) -> int:
    _reconfigure_stdio()
    parser = argparse.ArgumentParser(
        prog="watch-prs.py",
        description="Print one line per event on the followed pull requests.",
    )
    parser.add_argument(
        "--state",
        default=None,
        help="state directory (default: .loop/config.json stateDir, else $LOOP_STATE)",
    )
    parser.add_argument("--once", action="store_true", help="do one pass and exit")
    parser.add_argument(
        "--interval",
        type=float,
        default=None,
        help="seconds between passes (default $WATCH_INTERVAL or 60)",
    )
    parser.add_argument(
        "--trusted-login",
        action="append",
        default=None,
        help="a login whose reviews and comments are tagged trusted (repeatable)",
    )
    parser.add_argument(
        "--status-context",
        action="append",
        default=None,
        help="a commit status context that signals a finished review bot (repeatable)",
    )
    args = parser.parse_args(argv)

    try:
        interval = _parse_interval(args.interval)
    except ValueError as exc:
        emit(f"WATCH_ERROR {_one_line(exc)}")
        return 2

    cwd = Path.cwd()
    try:
        state_dir = resolve_state(args.state, cwd)
        trusted = resolve_trusted_logins(args.trusted_login, cwd)
    except StateError as exc:
        emit(f"WATCH_ERROR invalid .loop/config.json: {_one_line(exc)}")
        return 2

    if state_dir is None:
        emit(
            "WATCH_ERROR no state directory: pass --state, set LOOP_STATE, "
            "or run inside a repository with .loop/config.json"
        )
        return 2
    contexts = tuple(args.status_context or ()) or DEFAULT_STATUS_CONTEXTS

    try:
        me = str(gh_json("user", jq=".login") or "").strip()
    except GhError as exc:
        emit(f"WATCH_ERROR cannot read the gh login: {_one_line(exc)}")
        return 1
    if not me:
        emit("WATCH_ERROR cannot read the gh login: empty login")
        return 1

    watch_path = state_dir / "watch.json"
    seen_path = state_dir / "watch-seen.json"
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        emit(f"WATCH_ERROR cannot create state directory {state_dir}: {_one_line(exc)}")
        return 1

    errors: dict[str, float] = {}
    while True:
        try:
            seen = load_json(seen_path, {})
            watch_list = load_json(watch_path, [])
        except StateError as exc:
            emit(f"WATCH_ERROR {_one_line(exc)}")
            return 1
        if not isinstance(seen, dict):
            emit(f"WATCH_ERROR {seen_path}: expected a JSON object")
            return 1
        if not isinstance(watch_list, list):
            emit(
                f"WATCH_ERROR {watch_path}: expected a list of "
                '{"repo": "owner/name", "number": N} entries'
            )
            return 1
        for index, entry in enumerate(watch_list):
            if (
                not isinstance(entry, dict)
                or not isinstance(entry.get("repo"), str)
                or not loop_common.REPO_NAME_RE.fullmatch(entry["repo"].strip())
                or type(entry.get("number")) is not int
                or entry["number"] <= 0
            ):
                bad_key = f"bad-entry:{index}"
                now_mono = time.monotonic()
                if bad_key not in errors or now_mono - errors[bad_key] > ERROR_REPORT_SECONDS:
                    errors[bad_key] = now_mono
                    emit(
                        f"WATCH_ERROR {watch_path}[{index}] invalid entry "
                        '(expected "owner/name" repo string and positive integer number)'
                    )
                continue
            repo = entry["repo"].strip()
            number = entry["number"]
            key = f"{repo}#{number}"
            try:
                check(repo, number, me, seen, trusted, contexts)
                errors.pop(key, None)
            except Exception as exc:  # one bad PR must not stop the watch, but never stay silent
                now_mono = time.monotonic()
                if key not in errors or now_mono - errors[key] > ERROR_REPORT_SECONDS:
                    errors[key] = now_mono
                    emit(f"WATCH_ERROR {key} {_one_line(exc)}")
        try:
            save_json(seen_path, seen)
        except OSError as exc:
            emit(f"WATCH_ERROR cannot write {seen_path}: {_one_line(exc)}")
            if args.once:
                return 1
        if args.once:
            return 0
        time.sleep(interval)


if __name__ == "__main__":
    sys.exit(main())
