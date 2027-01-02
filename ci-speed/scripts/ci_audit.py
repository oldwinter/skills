#!/usr/bin/env python3
"""Split recent GitHub Actions or GitLab CI jobs into queue, setup, and run time.

The point is the number dashboards hide by default: how much of a job's wall
time was spent waiting for a machine and doing setup, versus doing the work
that produced the result. Run it before optimizing, and again after.

    python3 scripts/ci_audit.py --workflow CI --limit 20
    python3 scripts/ci_audit.py --forge gitlab --repo group/project --limit 20
    python3 scripts/ci_audit.py --repo owner/name --json > audit.json

Requires `gh` (GitHub Actions) or `glab` (GitLab CI) authenticated for the
repository. Standard library only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import subprocess  # nosec B404 - fixed gh/glab argv
import sys
from collections import defaultdict
from collections.abc import Callable
from typing import Any, Final
from urllib.parse import quote, unquote, urlparse

DEFAULT_SETUP_PATTERN: Final = (
    r"^(set up job|set up |run [^/]+/(?:checkout|setup-|cache|upload-artifact|download-artifact)|"
    r"checkout|install|cache|download|initialize|post |complete job|upload )"
)
GITLAB_CMD_SETUP_PATTERN: Final = (
    r"^(?:\.? ?\S*setup|\.? ?\S*ci_ap[kt]|mkdir -p |export |"
    r"(?:apk|apt|apt-get|brew|pip|pip3|uv|npm|pnpm|yarn|bundle|cargo|go|choco|winget)\s+"
    r"(?:add|update|install|sync|ci|restore|fetch|mod download))"
)
GITLAB_CMD_SETUP_RE: Final = re.compile(GITLAB_CMD_SETUP_PATTERN, re.IGNORECASE)
ANSI_RE: Final = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\r")
SECTION_MARKER_RE: Final = re.compile(r"section_(start|end):(\d+(?:\.\d+)?):([A-Za-z0-9_.:-]+)(?:\[[^\]]*\])?")
LINE_TS_RE: Final = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)\s+\S+\s+(.*)$")
SCRIPT_SECTIONS: Final = frozenset({"step_script", "build_script"})
GITHUB_COMPLETED_CONCLUSIONS: Final = frozenset({"success", "failure", "timed_out"})
GITLAB_COMPLETED_STATUSES: Final = frozenset({"success", "failed"})
CLI_TIMEOUT_SECONDS: Final = 60
MAX_JOB_PAGES: Final = 50


def _run_cli(argv: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(  # nosec B603 - argv is built here, not by a shell
            argv,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=CLI_TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError as exc:
        raise SystemExit(f"{argv[0]} not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise SystemExit(f"{argv[0]} timed out after {CLI_TIMEOUT_SECONDS}s") from exc


def _run_json_cli(
    argv: list[str],
    label: str,
    *,
    env: dict[str, str] | None = None,
    raw: bool = False,
) -> Any:
    result = _run_cli(argv, env=env)
    if result.returncode != 0:
        raise SystemExit(f"{label} failed: {result.stderr.strip()}")
    if raw:
        return result.stdout
    text = result.stdout.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{label} returned invalid JSON: {exc}") from exc


def run_gh(args: list[str]) -> Any:
    return _run_json_cli(["gh", *args], f"gh {' '.join(args)}")


def run_glab_api(path: str, *, host: str | None = None, raw: bool = False) -> Any:
    env = {**os.environ, "GITLAB_HOST": host} if host else None
    return _run_json_cli(["glab", "api", path], f"glab api {path}", env=env, raw=raw)


def _paginate_100(fetch_page: Callable[[int], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for page in range(1, MAX_JOB_PAGES + 1):
        batch = fetch_page(page)
        items.extend(batch)
        if len(batch) < 100:
            break
    return items


def parse_time(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def _non_negative_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return max(0.0, parsed)


def seconds(start: dt.datetime | None, end: dt.datetime | None) -> float:
    if start is None or end is None:
        return 0.0
    return max(0.0, (end - start).total_seconds())


def git_remote_url() -> str | None:
    try:
        result = _run_cli(["git", "config", "--get", "remote.origin.url"])
    except SystemExit:
        return None
    if result.returncode != 0:
        return None
    url = result.stdout.strip()
    return url or None


def _host_from_remote(remote_url: str) -> str:
    if "://" in remote_url:
        return (urlparse(remote_url).hostname or "").lower()
    if ":" in remote_url:
        left = remote_url.split(":", 1)[0]
        return left.rsplit("@", 1)[-1].lower()
    return remote_url.lower()


def detect_forge(
    explicit: str,
    remote_url: str | None,
    host: str | None,
    workflow: str | None,
) -> str:
    if explicit != "auto":
        return explicit
    if host:
        return "gitlab"
    if workflow:
        return "github"
    if remote_url:
        remote_host = _host_from_remote(remote_url)
        if remote_host == "github.com" or remote_host.endswith(".github.com"):
            return "github"
        if "gitlab" in remote_host:
            return "gitlab"
    if os.environ.get("GITLAB_HOST"):
        return "gitlab"
    return "github"


def _repo_path_from_remote(remote_url: str) -> str | None:
    if "://" in remote_url:
        path = urlparse(remote_url).path
    elif ":" in remote_url:
        path = remote_url.split(":", 1)[1]
    else:
        return None
    cleaned = path.strip("/").removesuffix(".git")
    return cleaned or None


def resolve_repo(explicit: str | None) -> str:
    if explicit is not None:
        cleaned = explicit.strip()
        if not cleaned:
            raise SystemExit("invalid GitHub repository; pass --repo owner/name")
        return cleaned
    result = _run_cli(["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"])
    if result.returncode != 0:
        raise SystemExit(f"gh repo view failed: {result.stderr.strip()}")
    resolved = result.stdout.strip()
    if not resolved:
        raise SystemExit("unable to determine GitHub repository; pass --repo owner/name")
    return resolved


def resolve_gitlab_project(explicit: str | None, remote_url: str | None) -> str:
    if explicit is not None:
        raw = explicit.strip()
        if raw.isdigit():
            return raw
        if "%" in raw and "/" not in raw:
            return raw
        cleaned = raw.strip("/").removesuffix(".git")
        if not cleaned:
            raise SystemExit("invalid GitLab project; pass --repo group/project or project ID")
        return quote(cleaned, safe="")
    path = _repo_path_from_remote(remote_url or "")
    if not path:
        raise SystemExit("unable to determine GitLab project; pass --repo group/project or project ID")
    return quote(path, safe="")


def _expect_github_runs(payload: Any, label: str) -> list[dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, dict):
        detail = payload.get("message") or payload.get("error")
        if detail is not None:
            raise SystemExit(f"{label} returned an error: {detail}")
        raise SystemExit(f"{label} returned unexpected JSON object instead of a list")
    if not isinstance(payload, list):
        raise SystemExit(f"{label} returned unexpected {type(payload).__name__} instead of a list")
    return [item for item in payload if isinstance(item, dict)]


def _expect_github_jobs(payload: Any, endpoint: str) -> list[dict[str, Any]]:
    if payload is None:
        return []
    if not isinstance(payload, dict):
        raise SystemExit(
            f"gh api {endpoint} returned unexpected {type(payload).__name__} instead of a JSON object"
        )
    if "jobs" not in payload:
        detail = payload.get("message") or payload.get("error")
        if detail is not None:
            raise SystemExit(f"gh api {endpoint} returned an error: {detail}")
        raise SystemExit(f"gh api {endpoint} returned JSON object missing 'jobs'")
    jobs = payload["jobs"]
    if not isinstance(jobs, list):
        raise SystemExit(
            f"gh api {endpoint} returned unexpected 'jobs' type {type(jobs).__name__} instead of a list"
        )
    return [job for job in jobs if isinstance(job, dict)]


def completed_runs(
    repo: str,
    workflow: str | None,
    limit: int,
    *,
    gh: Callable[[list[str]], Any] | None = None,
) -> list[dict[str, Any]]:
    gh_fn = gh or run_gh
    args = [
        "run",
        "list",
        "--repo",
        repo,
        "--status",
        "completed",
        "--limit",
        str(limit),
        "--json",
        "databaseId,conclusion,createdAt",
    ]
    if workflow:
        args += ["--workflow", workflow]
    runs = _expect_github_runs(gh_fn(args), "gh run list")
    return [run for run in runs if run.get("conclusion") in GITHUB_COMPLETED_CONCLUSIONS]


def _fetch_github_run_jobs(
    repo: str,
    run_id: Any,
    gh: Callable[[list[str]], Any],
) -> list[dict[str, Any]]:
    def fetch_page(page: int) -> list[dict[str, Any]]:
        endpoint = f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100&page={page}"
        return _expect_github_jobs(gh(["api", endpoint]), endpoint)

    return _paginate_100(fetch_page)


def collate(
    repo: str,
    runs: list[dict[str, Any]],
    setup_pattern: re.Pattern[str],
    *,
    gh: Callable[[list[str]], Any] | None = None,
) -> dict[str, Any]:
    gh_fn = gh or run_gh
    jobs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    steps: dict[str, list[float]] = defaultdict(list)
    for run in runs:
        if not isinstance(run, dict):
            continue
        run_id = run.get("databaseId")
        if run_id is None:
            continue
        for job in _fetch_github_run_jobs(repo, run_id, gh_fn):
            conclusion = job.get("conclusion")
            if conclusion is not None and conclusion not in GITHUB_COMPLETED_CONCLUSIONS:
                continue
            name = job.get("name")
            started = parse_time(job.get("started_at"))
            completed = parse_time(job.get("completed_at"))
            created = parse_time(job.get("created_at")) or parse_time(run.get("createdAt"))
            if not name or started is None or completed is None:
                continue
            setup = 0.0
            work = 0.0
            slow_steps: list[tuple[str, float]] = []
            raw_steps = job.get("steps")
            for step in raw_steps if isinstance(raw_steps, list) else []:
                if not isinstance(step, dict):
                    continue
                if step.get("conclusion") == "skipped":
                    continue
                step_start = parse_time(step.get("started_at"))
                step_end = parse_time(step.get("completed_at"))
                if step_start is None or step_end is None:
                    continue
                duration = seconds(step_start, step_end)
                step_name = str(step.get("name", ""))
                if setup_pattern.search(step_name.lower()):
                    setup += duration
                else:
                    work += duration
                steps[step_name].append(round(duration, 1))
                if duration > 0.4:
                    slow_steps.append((step_name, round(duration, 1)))
            jobs[str(name)].append(
                {
                    "run": run_id,
                    "conclusion": conclusion,
                    "queue": round(seconds(created, started), 1),
                    "total": round(seconds(started, completed), 1),
                    "setup": round(setup, 1),
                    "work": round(work, 1),
                    "steps": slow_steps,
                }
            )
    return {"jobs": jobs, "steps": steps}


def _split_gitlab_trace_with_sections(
    trace_text: str,
    started_at: str | None,
    finished_at: str | None,
    setup_pattern: re.Pattern[str],
    *,
    duration_hint: float | None = None,
) -> tuple[float, float, list[tuple[str, float]], list[tuple[str, float]]]:
    """Split a GitLab CI job trace into (setup_seconds, work_seconds, slow_steps, all_sections)."""
    start_dt = parse_time(started_at)
    finish_dt = parse_time(finished_at)
    total = seconds(start_dt, finish_dt)
    if total == 0.0 and duration_hint is not None:
        total = max(0.0, float(duration_hint))

    clean = ANSI_RE.sub("", trace_text)
    section_starts: dict[str, float] = {}
    section_durations: list[tuple[str, float]] = []
    in_step_script = False
    work_start: dt.datetime | None = None
    saw_setup_cmd_in_script = False
    step_script_start_ts: dt.datetime | None = None
    step_script_end_ts: dt.datetime | None = None

    for raw_line in clean.splitlines():
        ts_match = LINE_TS_RE.match(raw_line)
        line_ts = parse_time(ts_match.group(1)) if ts_match else None
        body = ts_match.group(2) if ts_match else raw_line

        for sec in SECTION_MARKER_RE.finditer(body):
            kind, epoch_s, name = sec.group(1), float(sec.group(2)), sec.group(3)
            if kind == "start":
                section_starts[name] = epoch_s
                if name in SCRIPT_SECTIONS:
                    in_step_script = True
                    if line_ts is not None and step_script_start_ts is None:
                        step_script_start_ts = line_ts
            elif kind == "end":
                started_epoch = section_starts.pop(name, None)
                if started_epoch is not None and epoch_s >= started_epoch:
                    section_durations.append((name, round(epoch_s - started_epoch, 1)))
                if name in SCRIPT_SECTIONS:
                    in_step_script = False
                    if line_ts is not None and step_script_end_ts is None:
                        step_script_end_ts = line_ts

        cmd_body = SECTION_MARKER_RE.sub("", body).lstrip()
        if in_step_script and line_ts is not None and work_start is None and cmd_body.startswith("$ "):
            cmd = cmd_body[2:].strip()
            if setup_pattern.search(cmd.lower()) or GITLAB_CMD_SETUP_RE.search(cmd):
                saw_setup_cmd_in_script = True
            else:
                work_start = line_ts

    if work_start is not None and (start_dt is not None or total > 0 or step_script_end_ts is not None):
        end_dt = step_script_end_ts or finish_dt or work_start
        raw_work = max(0.0, (end_dt - work_start).total_seconds())
        work_s = min(total, raw_work) if total > 0 else raw_work
        setup_s = (
            max(0.0, total - work_s)
            if total > 0
            else seconds(start_dt or step_script_start_ts, work_start)
        )
    elif saw_setup_cmd_in_script:
        # Every timestamped command observed inside step_script was setup (e.g. failed mirror install).
        work_s = 0.0
        setup_s = total if total > 0 else sum(dur for _, dur in section_durations)
    else:
        step_total = sum(dur for name, dur in section_durations if name in SCRIPT_SECTIONS)
        if step_total > 0 or section_durations:
            work_s = min(total, step_total) if total > 0 else step_total
            setup_s = max(0.0, total - work_s) if total > 0 else sum(
                dur for name, dur in section_durations if name not in SCRIPT_SECTIONS
            )
        else:
            work_s = total
            setup_s = 0.0

    slow_steps = [(name, dur) for name, dur in section_durations if dur > 0.4]
    return round(setup_s, 1), round(work_s, 1), slow_steps, section_durations


def split_gitlab_trace(
    trace_text: str,
    started_at: str | None,
    finished_at: str | None,
    setup_pattern: re.Pattern[str],
    *,
    duration_hint: float | None = None,
) -> tuple[float, float, list[tuple[str, float]]]:
    """Split a GitLab CI job trace into (setup_seconds, work_seconds, slow_steps)."""
    setup_s, work_s, slow_steps, _ = _split_gitlab_trace_with_sections(
        trace_text,
        started_at,
        finished_at,
        setup_pattern,
        duration_hint=duration_hint,
    )
    return setup_s, work_s, slow_steps


def _expect_gitlab_list(payload: Any, endpoint: str) -> list[Any]:
    if payload is None:
        return []
    if isinstance(payload, dict):
        detail = payload.get("message") or payload.get("error_description") or payload.get("error")
        if detail is not None:
            raise SystemExit(f"glab api {endpoint} returned an error: {detail}")
        raise SystemExit(f"glab api {endpoint} returned unexpected JSON object instead of a list")
    if not isinstance(payload, list):
        raise SystemExit(
            f"glab api {endpoint} returned unexpected {type(payload).__name__} instead of a list"
        )
    return payload


def completed_gitlab_pipelines(
    project: str,
    host: str | None,
    limit: int,
    *,
    glab: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    glab_fn = glab or run_glab_api
    pipelines: list[dict[str, Any]] = []
    for page in range(1, MAX_JOB_PAGES + 1):
        if len(pipelines) >= limit:
            break
        path = f"projects/{project}/pipelines?per_page=100&page={page}"
        batch = _expect_gitlab_list(glab_fn(path, host=host), path)
        if not batch:
            break
        for pipe in batch:
            if not isinstance(pipe, dict):
                continue
            if pipe.get("status") in GITLAB_COMPLETED_STATUSES:
                pipelines.append(pipe)
                if len(pipelines) >= limit:
                    break
        if len(batch) < 100:
            break
    return pipelines


def _fetch_gitlab_pipeline_jobs(
    project: str,
    pid: Any,
    host: str | None,
    glab: Callable[..., Any],
) -> list[dict[str, Any]]:
    def fetch_page(page: int) -> list[Any]:
        path = f"projects/{project}/pipelines/{pid}/jobs?per_page=100&page={page}"
        return _expect_gitlab_list(glab(path, host=host), path)

    return [job for job in _paginate_100(fetch_page) if isinstance(job, dict)]


def collate_gitlab(
    project: str,
    pipelines: list[dict[str, Any]],
    setup_pattern: re.Pattern[str],
    *,
    host: str | None = None,
    trace_samples: int = 3,
    glab: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    glab_fn = glab or run_glab_api
    jobs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    steps: dict[str, list[float]] = defaultdict(list)
    sampled: dict[str, int] = defaultdict(int)
    for pipe in pipelines:
        if not isinstance(pipe, dict):
            continue
        pid = pipe.get("id")
        if pid is None:
            continue
        for job in _fetch_gitlab_pipeline_jobs(project, pid, host, glab_fn):
            status = job.get("status")
            duration = _non_negative_float(job.get("duration"))
            raw_name = job.get("name")
            if status not in GITLAB_COMPLETED_STATUSES or duration is None or not raw_name:
                continue
            name = str(raw_name)
            queue_s = round(_non_negative_float(job.get("queued_duration")) or 0.0, 1)
            total_s = round(duration, 1)
            setup_s: float | None = None
            work_s: float | None = None
            slow_steps: list[tuple[str, float]] = []
            job_id = job.get("id")
            if job_id is not None and sampled[name] < trace_samples:
                sampled[name] += 1
                trace = glab_fn(
                    f"projects/{project}/jobs/{job_id}/trace", host=host, raw=True
                )
                setup_s, work_s, slow_steps, all_sections = _split_gitlab_trace_with_sections(
                    str(trace or ""),
                    job.get("started_at"),
                    job.get("finished_at"),
                    setup_pattern,
                    duration_hint=total_s,
                )
                for sec_name, sec_dur in all_sections:
                    steps[f"section:{sec_name}"].append(sec_dur)
            jobs[name].append(
                {
                    "run": pid,
                    "conclusion": status,
                    "queue": queue_s,
                    "total": total_s,
                    "setup": setup_s,
                    "work": work_s,
                    "steps": slow_steps,
                }
            )
    return {"jobs": jobs, "steps": steps}


def _avg(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


def summarize(collated: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for name, samples in collated["jobs"].items():
        setups = [sample["setup"] for sample in samples if sample.get("setup") is not None]
        works = [sample["work"] for sample in samples if sample.get("work") is not None]
        rows.append(
            {
                "job": name,
                "runs": len(samples),
                "queue_avg": _avg([sample["queue"] for sample in samples]) or 0.0,
                "total_avg": _avg([sample["total"] for sample in samples]) or 0.0,
                "setup_avg": _avg(setups),
                "work_avg": _avg(works),
                "total_max": max(sample["total"] for sample in samples),
                "queue_max": max(sample["queue"] for sample in samples),
                "slowest_sample": max(samples, key=lambda sample: sample["total"]),
            }
        )
    rows.sort(key=lambda row: (row["total_avg"] + row["queue_avg"]), reverse=True)
    slow_steps = [
        {"step": name, "avg_seconds": _avg(values) or 0.0, "samples": len(values)}
        for name, values in collated["steps"].items()
    ]
    slow_steps.sort(key=lambda row: row["avg_seconds"], reverse=True)
    return {"jobs": rows, "slowest_steps": slow_steps[:15]}


def _fmt_opt(value: float | None) -> str:
    return f"{value:7.1f}" if value is not None else f"{'-':>7}"


def print_report(summary: dict[str, Any], repo: str, scope: str | None) -> None:
    print(f"repo {repo} | workflow {scope or 'all'} | {len(summary['jobs'])} jobs ranked by queue + run\n")
    print(f"{'job':30} {'n':>3} {'queue':>7} {'setup':>7} {'work':>7} {'run':>7} {'max':>7}")
    for row in summary["jobs"]:
        print(
            f"{row['job'][:30]:30} {row['runs']:3} {row['queue_avg']:7.1f} "
            f"{_fmt_opt(row['setup_avg'])} {_fmt_opt(row['work_avg'])} {row['total_avg']:7.1f} "
            f"{row['total_max']:7.1f}"
        )
    if summary["slowest_steps"]:
        print("\nslowest steps (average seconds):")
        for row in summary["slowest_steps"]:
            print(f"{row['step'][:52]:52} {row['avg_seconds']:8.1f}  n={row['samples']}")

    queue_bound = [row for row in summary["jobs"] if row["queue_avg"] > row["total_avg"]]
    if queue_bound:
        names = ", ".join(row["job"] for row in queue_bound)
        print(f"\nqueue-bound jobs (waiting beats running): {names}")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass

    parser = argparse.ArgumentParser(
        description="Split GitHub Actions or GitLab CI job time into queue, setup, and run"
    )
    parser.add_argument(
        "--forge",
        choices=("auto", "github", "gitlab"),
        default="auto",
        help="CI forge API to query (default: auto from git remote / flags)",
    )
    parser.add_argument("--repo", help="owner/name (GitHub) or group/project / numeric ID (GitLab)")
    parser.add_argument("--workflow", help="workflow name or file (GitHub Actions)")
    parser.add_argument("--host", help="GitLab base URL (e.g. https://gitlab.example.com)")
    parser.add_argument("--limit", type=int, default=30, help="completed runs/pipelines to inspect (default 30)")
    parser.add_argument(
        "--trace-samples",
        type=int,
        default=3,
        help="GitLab traces per job name to split setup vs work (default 3; 0 skips traces)",
    )
    parser.add_argument(
        "--setup-regex",
        default=DEFAULT_SETUP_PATTERN,
        help="case-insensitive step/command pattern counted as setup",
    )
    parser.add_argument("--json", action="store_true", help="print the summary as JSON")
    args = parser.parse_args(argv)

    if args.limit < 1:
        parser.error("--limit must be positive")
    if args.trace_samples < 0:
        parser.error("--trace-samples must be non-negative")
    try:
        setup_pattern = re.compile(args.setup_regex, re.IGNORECASE)
    except re.error as exc:
        parser.error(f"invalid --setup-regex: {exc}")

    remote_url = git_remote_url() if not args.repo or args.forge == "auto" else None
    forge = detect_forge(args.forge, remote_url, args.host, args.workflow)

    if forge == "gitlab":
        repo_encoded = resolve_gitlab_project(args.repo, remote_url)
        display_repo = unquote(repo_encoded)
        runs = completed_gitlab_pipelines(repo_encoded, args.host, args.limit)
        if not runs:
            print("no completed pipelines found", file=sys.stderr)
            return 1
        summary = summarize(
            collate_gitlab(
                repo_encoded, runs, setup_pattern, host=args.host, trace_samples=args.trace_samples
            )
        )
        scope: str | None = "gitlab"
    else:
        display_repo = resolve_repo(args.repo)
        runs = completed_runs(display_repo, args.workflow, args.limit)
        if not runs:
            print("no completed runs found", file=sys.stderr)
            return 1
        summary = summarize(collate(display_repo, runs, setup_pattern))
        scope = args.workflow

    if args.json:
        print(
            json.dumps(
                {"forge": forge, "repo": display_repo, "workflow": scope, "runs": len(runs), **summary},
                indent=2,
            )
        )
    else:
        print_report(summary, display_repo, scope)
        print(f"\nfrom {len(runs)} completed runs ({forge})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
