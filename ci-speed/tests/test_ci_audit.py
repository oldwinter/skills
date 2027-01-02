"""Tests for the CI audit's timing, forge detection, pagination, and trace parsing."""

from __future__ import annotations

import datetime as dt
import io
import json
import re
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import ci_audit  # noqa: E402

START = dt.datetime(2026, 1, 1, 12, 0, 0, tzinfo=dt.timezone.utc)


class SecondsTests(unittest.TestCase):
    def test_missing_endpoints_count_as_zero(self) -> None:
        self.assertEqual(ci_audit.seconds(None, START), 0.0)
        self.assertEqual(ci_audit.seconds(START, None), 0.0)

    def test_never_returns_negative_time(self) -> None:
        self.assertEqual(ci_audit.seconds(START, START - dt.timedelta(seconds=5)), 0.0)

    def test_returns_elapsed_seconds(self) -> None:
        self.assertEqual(ci_audit.seconds(START, START + dt.timedelta(seconds=12.5)), 12.5)


class ParseTimeTests(unittest.TestCase):
    def test_parses_zulu_timestamps(self) -> None:
        parsed = ci_audit.parse_time("2026-01-01T12:00:00Z")
        self.assertEqual(parsed, START)

    def test_none_and_invalid_strings_stay_none(self) -> None:
        self.assertIsNone(ci_audit.parse_time(None))
        self.assertIsNone(ci_audit.parse_time("not-a-timestamp"))
        self.assertIsNone(ci_audit.parse_time(12345))  # type: ignore[arg-type]

    def test_naive_timestamp_normalizes_to_utc_for_seconds(self) -> None:
        naive = ci_audit.parse_time("2026-01-01T12:00:10")
        self.assertIsNotNone(naive)
        self.assertEqual(ci_audit.seconds(START, naive), 10.0)


class SummarizeTests(unittest.TestCase):
    def test_averages_and_ranks_by_queue_plus_run(self) -> None:
        summary = ci_audit.summarize(
            {
                "jobs": {
                    "queued": [
                        {"run": 1, "queue": 300.0, "total": 20.0, "setup": 2.0, "work": 18.0, "steps": []},
                        {"run": 2, "queue": 100.0, "total": 40.0, "setup": 4.0, "work": 36.0, "steps": []},
                    ],
                    "busy": [
                        {"run": 3, "queue": 0.0, "total": 200.0, "setup": 10.0, "work": 190.0, "steps": []},
                    ],
                },
                "steps": {"Run tests": [190.0], "Set up uv": [0.2, 0.4]},
            }
        )
        self.assertEqual([row["job"] for row in summary["jobs"]], ["queued", "busy"])
        queued = summary["jobs"][0]
        self.assertEqual(queued["queue_avg"], 200.0)
        self.assertEqual(queued["total_avg"], 30.0)
        self.assertEqual(queued["total_max"], 40.0)
        self.assertEqual(summary["slowest_steps"][0]["step"], "Run tests")

    def test_ignores_untraced_none_samples_and_preserves_none_when_all_untraced(self) -> None:
        summary = ci_audit.summarize(
            {
                "jobs": {
                    "lint": [
                        {"run": 1, "queue": 1.0, "total": 30.0, "setup": 10.0, "work": 20.0, "steps": []},
                        {"run": 2, "queue": 1.0, "total": 30.0, "setup": None, "work": None, "steps": []},
                    ],
                    "untraced": [
                        {"run": 1, "queue": 2.0, "total": 50.0, "setup": None, "work": None, "steps": []},
                    ],
                },
                "steps": {},
            }
        )
        by_name = {row["job"]: row for row in summary["jobs"]}
        self.assertEqual(by_name["lint"]["setup_avg"], 10.0)
        self.assertEqual(by_name["lint"]["work_avg"], 20.0)
        self.assertIsNone(by_name["untraced"]["setup_avg"])
        self.assertIsNone(by_name["untraced"]["work_avg"])

        buf = io.StringIO()
        with redirect_stdout(buf):
            ci_audit.print_report(summary, "group/project", "gitlab")
        text = buf.getvalue()
        self.assertIn("untraced", text)
        self.assertIn("      -", text)
        self.assertIn("queue", text)
        self.assertIn("work", text)
        self.assertIn("run", text)

    def test_empty_input_is_empty(self) -> None:
        summary = ci_audit.summarize({"jobs": {}, "steps": {}})
        self.assertEqual(summary["jobs"], [])
        self.assertEqual(summary["slowest_steps"], [])


class SetupPatternTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pattern = re.compile(ci_audit.DEFAULT_SETUP_PATTERN, re.IGNORECASE)

    def test_counts_known_setup_steps(self) -> None:
        for name in (
            "Set up job",
            "Run actions/checkout@abc",
            "Run actions/setup-python@v5",
            "Run actions/cache@v4",
            "Run astral-sh/setup-uv@v3",
            "Install dependencies",
            "cache restore",
        ):
            with self.subTest(name=name):
                self.assertIsNotNone(self.pattern.search(name.lower()))

    def test_does_not_count_real_work(self) -> None:
        for name in ("Run tests", "Lint", "Build", "Validate"):
            with self.subTest(name=name):
                self.assertIsNone(self.pattern.search(name.lower()))


class CollationAndPaginationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pattern = re.compile(ci_audit.DEFAULT_SETUP_PATTERN, re.IGNORECASE)

    def test_github_collate_paginates_beyond_100_jobs(self) -> None:
        page1 = [
            {
                "name": f"shard-{i}",
                "conclusion": "success",
                "created_at": "2026-01-01T12:00:00Z",
                "started_at": "2026-01-01T12:00:05Z",
                "completed_at": "2026-01-01T12:00:25Z",
                "steps": [
                    {"name": "Checkout", "started_at": "2026-01-01T12:00:05Z", "completed_at": "2026-01-01T12:00:10Z"},
                    {"name": "Test", "started_at": "2026-01-01T12:00:10Z", "completed_at": "2026-01-01T12:00:25Z"},
                ],
            }
            for i in range(100)
        ]
        page2 = [
            {
                "name": "final-job",
                "conclusion": "success",
                "created_at": "2026-01-01T12:00:00Z",
                "started_at": "2026-01-01T12:00:10Z",
                "completed_at": "2026-01-01T12:00:40Z",
                "steps": [],
            }
        ]
        calls: list[list[str]] = []

        def fake_gh(args: list[str]):
            calls.append(args)
            if args[1].endswith("&page=1"):
                return {"jobs": page1}
            if args[1].endswith("&page=2"):
                return {"jobs": page2}
            raise AssertionError(f"Unexpected call: {args}")

        collated = ci_audit.collate("o/r", [{"databaseId": 42, "createdAt": "2026-01-01T12:00:00Z"}], self.pattern, gh=fake_gh)
        self.assertEqual(len(calls), 2)
        self.assertIn("final-job", collated["jobs"])
        self.assertEqual(collated["jobs"]["shard-0"][0]["setup"], 5.0)
        self.assertEqual(collated["jobs"]["shard-0"][0]["work"], 15.0)

    def test_gitlab_collate_paginates_jobs_and_handles_zero_trace_samples(self) -> None:
        page1 = [{"id": i, "name": "build", "status": "success", "duration": 20.0, "queued_duration": 3.0} for i in range(100)]
        page2 = [{"id": 101, "name": "deploy", "status": "success", "duration": 10.0, "queued_duration": 1.0}]
        calls: list[str] = []

        def fake_glab(path: str, *, host=None, raw: bool = False):
            calls.append(path)
            if path.endswith("&page=1"):
                return page1
            if path.endswith("&page=2"):
                return page2
            raise AssertionError(f"Unexpected call: {path}")

        collated = ci_audit.collate_gitlab(
            "group%2Fproj", [{"id": 7}], self.pattern, trace_samples=0, glab=fake_glab
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(collated["jobs"]["build"]), 100)
        self.assertIn("deploy", collated["jobs"])
        self.assertIsNone(collated["jobs"]["deploy"][0]["setup"])

    def test_github_filters_cancelled_and_skipped_runs_and_jobs(self) -> None:
        runs = ci_audit.completed_runs(
            "o/r",
            "CI",
            10,
            gh=lambda _args: [
                {"databaseId": 1, "conclusion": "success", "createdAt": "2026-01-01T12:00:00Z"},
                {"databaseId": 2, "conclusion": "cancelled", "createdAt": "2026-01-01T12:00:00Z"},
                {"databaseId": 3, "conclusion": "skipped", "createdAt": "2026-01-01T12:00:00Z"},
                {"databaseId": 4, "conclusion": "failure", "createdAt": "2026-01-01T12:00:00Z"},
            ],
        )
        self.assertEqual([r["databaseId"] for r in runs], [1, 4])

        collated = ci_audit.collate(
            "o/r",
            runs[:1],
            self.pattern,
            gh=lambda _args: {
                "jobs": [
                    {
                        "name": "test",
                        "conclusion": "cancelled",
                        "created_at": "2026-01-01T12:00:00Z",
                        "started_at": "2026-01-01T12:00:01Z",
                        "completed_at": "2026-01-01T12:00:02Z",
                        "steps": [],
                    },
                    {
                        "name": "test",
                        "conclusion": "success",
                        "created_at": "2026-01-01T12:00:00Z",
                        "started_at": "2026-01-01T12:00:05Z",
                        "completed_at": "2026-01-01T12:00:25Z",
                        "steps": [],
                    },
                ]
            },
        )
        self.assertEqual(len(collated["jobs"]["test"]), 1)
        self.assertEqual(collated["jobs"]["test"][0]["total"], 20.0)

    def test_completed_gitlab_pipelines_respects_max_pages_cap(self) -> None:
        pages_seen: list[str] = []

        def fake_glab(path: str, *, host=None, raw: bool = False):
            pages_seen.append(path)
            # Return 100 skipped pipelines per page to prove pagination terminates at MAX_JOB_PAGES
            return [{"id": i, "status": "skipped"} for i in range(100)]

        with patch.object(ci_audit, "MAX_JOB_PAGES", 3):
            pipes = ci_audit.completed_gitlab_pipelines("g%2Fp", None, 5, glab=fake_glab)
        self.assertEqual(pipes, [])
        self.assertEqual(len(pages_seen), 3)

    def test_gitlab_pagination_surfaces_error_dicts_and_skips_non_dict_items(self) -> None:
        # Empty response body (None) still maps cleanly to an empty page
        self.assertEqual(
            ci_audit.completed_gitlab_pipelines("g%2Fp", None, 5, glab=lambda *a, **k: None),
            [],
        )
        empty_collated = ci_audit.collate_gitlab(
            "g%2Fp", [{"id": 1}], self.pattern, glab=lambda *a, **k: None
        )
        self.assertEqual(empty_collated["jobs"], {})

        # Error dicts and other non-list payloads fail loudly instead of silently truncating
        for payload, expected in (
            ({"message": "404 Project Not Found"}, "404 Project Not Found"),
            ({"error": "invalid_token"}, "invalid_token"),
            ({"unexpected": True}, "unexpected JSON object"),
            ("gateway error", "unexpected str"),
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(SystemExit) as ctx:
                    ci_audit.completed_gitlab_pipelines("g%2Fp", None, 5, glab=lambda *a, **k: payload)
                self.assertIn(expected, str(ctx.exception))

        # Mid-pagination error on page 2 must raise rather than silently returning page 1 only
        page1 = [{"id": i, "name": "build", "status": "success", "duration": 10.0, "queued_duration": 1.0} for i in range(100)]

        def failing_page2(path: str, *, host=None, raw: bool = False):
            if path.endswith("&page=1"):
                return page1
            return {"message": "500 Internal Server Error"}

        with self.assertRaises(SystemExit) as ctx:
            ci_audit.collate_gitlab("g%2Fp", [{"id": 7}], self.pattern, trace_samples=0, glab=failing_page2)
        self.assertIn("500 Internal Server Error", str(ctx.exception))

        # Non-dict list elements are skipped safely without AttributeError
        pipes = ci_audit.completed_gitlab_pipelines(
            "g%2Fp",
            None,
            5,
            glab=lambda *a, **k: [None, "junk", {"id": 9, "status": "success"}],
        )
        self.assertEqual([p["id"] for p in pipes], [9])

        collated = ci_audit.collate_gitlab(
            "g%2Fp",
            [None, {"id": 9}],
            self.pattern,
            trace_samples=0,
            glab=lambda *a, **k: [
                None,
                {"id": 11, "name": "bad-dur", "status": "success", "duration": "NaN", "queued_duration": -5},
                {"id": 10, "name": "build", "status": "success", "duration": 12.0, "queued_duration": -2.0},
            ],
        )
        self.assertNotIn("bad-dur", collated["jobs"])
        self.assertEqual(len(collated["jobs"]["build"]), 1)
        self.assertEqual(collated["jobs"]["build"][0]["total"], 12.0)
        self.assertEqual(collated["jobs"]["build"][0]["queue"], 0.0)

    def test_github_surfaces_error_payloads_and_skips_non_dict_entries(self) -> None:
        # Empty response maps cleanly to empty
        self.assertEqual(ci_audit.completed_runs("o/r", None, 5, gh=lambda _a: None), [])
        self.assertEqual(
            ci_audit.collate("o/r", [{"databaseId": 1}], self.pattern, gh=lambda _a: None)["jobs"],
            {},
        )

        # Error dicts and unexpected payload shapes fail loudly via SystemExit
        for payload, expected in (
            ({"message": "API rate limit exceeded"}, "API rate limit exceeded"),
            ({"unexpected": True}, "unexpected JSON object"),
            ("bad-response", "unexpected str"),
        ):
            with self.subTest(runs_payload=payload):
                with self.assertRaises(SystemExit) as ctx:
                    ci_audit.completed_runs("o/r", None, 5, gh=lambda _a: payload)
                self.assertIn(expected, str(ctx.exception))

        for payload, expected in (
            ({"message": "404 Not Found"}, "404 Not Found"),
            ({"jobs": None}, "unexpected 'jobs' type NoneType"),
            (["not-an-object"], "unexpected list"),
        ):
            with self.subTest(jobs_payload=payload):
                with self.assertRaises(SystemExit) as ctx:
                    ci_audit.collate("o/r", [{"databaseId": 1}], self.pattern, gh=lambda _a: payload)
                self.assertIn(expected, str(ctx.exception))

        # Non-dict list elements in runs/jobs/steps are skipped safely
        runs = ci_audit.completed_runs(
            "o/r", None, 5, gh=lambda _a: [None, "junk", {"databaseId": 7, "conclusion": "success"}]
        )
        self.assertEqual([r["databaseId"] for r in runs], [7])
        collated = ci_audit.collate(
            "o/r",
            [None, *runs],
            self.pattern,
            gh=lambda _a: {
                "jobs": [
                    None,
                    {
                        "name": "test",
                        "conclusion": "success",
                        "created_at": "2026-01-01T12:00:00Z",
                        "started_at": "2026-01-01T12:00:05Z",
                        "completed_at": "2026-01-01T12:00:15Z",
                        "steps": [
                            None,
                            {"name": "Pytest", "started_at": "2026-01-01T12:00:05Z", "completed_at": "2026-01-01T12:00:15Z"},
                        ],
                    },
                ]
            },
        )
        self.assertEqual(collated["jobs"]["test"][0]["work"], 10.0)


class GitLabHelpersTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pattern = re.compile(ci_audit.DEFAULT_SETUP_PATTERN, re.IGNORECASE)

    def test_detect_forge_from_remote_and_flags(self) -> None:
        self.assertEqual(
            ci_audit.detect_forge("auto", "https://github.com/owner/repo.git", None, None),
            "github",
        )
        self.assertEqual(
            ci_audit.detect_forge("auto", "ssh://git@gitlab.example.com:2222/group/repo.git", None, None),
            "gitlab",
        )
        self.assertEqual(
            ci_audit.detect_forge("auto", "https://git.internal.example/group/repo.git", "https://git.internal.example", None),
            "gitlab",
        )
        self.assertEqual(
            ci_audit.detect_forge("github", "https://gitlab.example.com/group/repo.git", None, None),
            "github",
        )
        # Hostname matching ignores repo path containing 'github.com'
        self.assertEqual(
            ci_audit.detect_forge("auto", "https://gitlab.example.com/team/github.com-mirror.git", None, None),
            "gitlab",
        )
        with self.assertRaises(SystemExit):
            ci_audit.resolve_repo("")
        with self.assertRaises(SystemExit):
            ci_audit.resolve_gitlab_project("", "https://gitlab.example.com/g/r.git")

    def test_resolve_gitlab_project_formats(self) -> None:
        self.assertEqual(ci_audit.resolve_gitlab_project("90", None), "90")
        self.assertEqual(ci_audit.resolve_gitlab_project("group/sub/repo", None), "group%2Fsub%2Frepo")
        self.assertEqual(
            ci_audit.resolve_gitlab_project(None, "ssh://git@gitlab.example.com:2222/group/sub/repo.git"),
            "group%2Fsub%2Frepo",
        )
        self.assertEqual(
            ci_audit.resolve_gitlab_project(None, "git@gitlab.example.com:group/repo.git"),
            "group%2Frepo",
        )
        for bad in ("/", ".git", "///"):
            with self.assertRaises(SystemExit):
                ci_audit.resolve_gitlab_project(bad, None)

    def test_split_gitlab_trace_with_iso_timestamps_and_build_script(self) -> None:
        trace = "\n".join(
            [
                "2026-01-01T12:00:00Z 00O section_start:100:prepare_executor",
                "2026-01-01T12:00:05Z 00O section_end:105:prepare_executor",
                "2026-01-01T12:00:05Z 00O section_start:105:build_script",
                "2026-01-01T12:00:06Z 01O $ apk add --no-cache shellcheck",
                "2026-01-01T12:00:20Z 01O $ pytest -q",
                "2026-01-01T12:00:50Z 00O section_end:150:build_script",
                "2026-01-01T12:00:50Z 00O section_start:150:upload_artifacts",
                "2026-01-01T12:01:00Z 00O section_end:160:upload_artifacts",
            ]
        )
        setup_s, work_s, steps = ci_audit.split_gitlab_trace(
            trace,
            "2026-01-01T12:00:00Z",
            "2026-01-01T12:01:00Z",
            self.pattern,
        )
        self.assertEqual(work_s, 30.0)
        self.assertEqual(setup_s, 30.0)
        self.assertEqual(steps, [("prepare_executor", 5.0), ("build_script", 45.0), ("upload_artifacts", 10.0)])

    def test_split_gitlab_trace_with_section_epochs_only(self) -> None:
        trace = "\n".join(
            [
                "section_start:100:restore_cache\r\x1b[0KRestoring cache",
                "section_end:115:restore_cache\r\x1b[0K",
                "section_start:115:step_script\r\x1b[0K$ pytest",
                "section_end:155:step_script\r\x1b[0K",
                "section_start:155:upload_cache\r\x1b[0K",
                "section_end:160:upload_cache\r\x1b[0K",
            ]
        )
        setup_s, work_s, _ = ci_audit.split_gitlab_trace(
            trace,
            "2026-01-01T12:00:00Z",
            "2026-01-01T12:01:00Z",
            self.pattern,
        )
        self.assertEqual(work_s, 40.0)
        self.assertEqual(setup_s, 20.0)

    def test_split_gitlab_trace_all_setup_failed_and_same_line_section_start(self) -> None:
        # All-setup failed step_script (e.g. hung pip install) must count as setup, not work
        failed_setup = "\n".join(
            [
                "2026-01-01T12:00:00Z 00O section_start:100:prepare_executor",
                "2026-01-01T12:00:05Z 00O section_end:105:prepare_executor",
                "2026-01-01T12:00:05Z 00O section_start:105:step_script",
                "2026-01-01T12:00:06Z 01O $ pip install -r requirements.txt",
                "2026-01-01T12:05:06Z 00O section_end:406:step_script",
            ]
        )
        setup_s, work_s, _ = ci_audit.split_gitlab_trace(
            failed_setup, "2026-01-01T12:00:00Z", "2026-01-01T12:05:06Z", self.pattern
        )
        self.assertEqual(setup_s, 306.0)
        self.assertEqual(work_s, 0.0)

        # Same-line section_start + '$ pytest part1' must detect work immediately
        same_line = "\n".join(
            [
                "2026-01-01T12:00:00Z 00O section_start:100:step_script[collapsed=true]\r\x1b[0K\x1b[32;1m$ pytest part1\x1b[0;m",
                "2026-01-01T12:00:20Z 01O $ pytest part2",
                "2026-01-01T12:00:40Z 00O section_end:140:step_script",
            ]
        )
        setup_s, work_s, _ = ci_audit.split_gitlab_trace(
            same_line, "2026-01-01T12:00:00Z", "2026-01-01T12:00:40Z", self.pattern
        )
        self.assertEqual(setup_s, 0.0)
        self.assertEqual(work_s, 40.0)

    def test_skipped_github_steps_and_fast_gitlab_sections_do_not_skew_averages(self) -> None:
        # GitHub skipped step must not add 0.0 to steps average
        collated = ci_audit.collate(
            "o/r",
            [{"databaseId": 1}, {"databaseId": 2}],
            self.pattern,
            gh=lambda args: {
                "jobs": [
                    {
                        "name": "ci",
                        "conclusion": "timed_out" if "/runs/1/" in args[1] else "success",
                        "created_at": "2026-01-01T12:00:00Z",
                        "started_at": "2026-01-01T12:00:00Z",
                        "completed_at": "2026-01-01T12:01:00Z",
                        "steps": [
                            {
                                "name": "Slow step",
                                "conclusion": "success" if "/runs/1/" in args[1] else "skipped",
                                "started_at": "2026-01-01T12:00:00Z" if "/runs/1/" in args[1] else None,
                                "completed_at": "2026-01-01T12:01:00Z" if "/runs/1/" in args[1] else None,
                            }
                        ],
                    }
                ]
            },
        )
        self.assertEqual(len(collated["jobs"]["ci"]), 2)
        self.assertEqual(collated["steps"]["Slow step"], [60.0])

        # GitLab fast sections <= 0.4s must remain in section average denominator
        traces = {
            10: "section_start:100:restore_cache\nsection_end:120:restore_cache\n",
            11: "section_start:100:restore_cache\nsection_end:100.2:restore_cache\n",
            12: "section_start:100:restore_cache\nsection_end:100.2:restore_cache\n",
        }

        def fake_glab(path: str, *, host=None, raw: bool = False):
            if "/jobs?" in path:
                pid = int(path.split("/pipelines/")[1].split("/")[0])
                return [{"id": pid, "name": "build", "status": "success", "duration": 25.0, "queued_duration": 0.0}]
            jid = int(path.split("/jobs/")[1].split("/")[0])
            return traces[jid]

        gl_collated = ci_audit.collate_gitlab(
            "g%2Fp", [{"id": 10}, {"id": 11}, {"id": 12}], self.pattern, trace_samples=3, glab=fake_glab
        )
        self.assertEqual(gl_collated["steps"]["section:restore_cache"], [20.0, 0.2, 0.2])


class MainTests(unittest.TestCase):
    def test_rejects_invalid_cli_flags(self) -> None:
        for argv in (["--limit", "0"], ["--trace-samples", "-1"], ["--setup-regex", "[unclosed"]):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                ci_audit.main(argv)

    def test_gitlab_main_json_decodes_repo_name(self) -> None:
        def fake_glab(path: str, *, host=None, raw: bool = False):
            if "/pipelines?" in path:
                return [{"id": 1, "status": "success"}]
            if "/jobs?" in path:
                return [{"id": 10, "name": "test", "status": "success", "duration": 15.0, "queued_duration": 2.0}]
            return ""

        buf = io.StringIO()
        with patch.object(ci_audit, "run_glab_api", side_effect=fake_glab), redirect_stdout(buf):
            code = ci_audit.main(["--forge", "gitlab", "--repo", "group/sub/proj", "--trace-samples", "0", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["repo"], "group/sub/proj")
        self.assertEqual(payload["jobs"][0]["job"], "test")
        self.assertIsNone(payload["jobs"][0]["setup_avg"])

    def test_github_main_json_and_cli_error_paths(self) -> None:
        def fake_gh(args: list[str]):
            if args[0] == "run":
                return [{"databaseId": 7, "conclusion": "success", "createdAt": "2026-01-01T12:00:00Z"}]
            return {
                "jobs": [
                    {
                        "name": "unit",
                        "conclusion": "success",
                        "created_at": "2026-01-01T12:00:00Z",
                        "started_at": "2026-01-01T12:00:05Z",
                        "completed_at": "2026-01-01T12:00:35Z",
                        "steps": [
                            {"name": "Checkout", "started_at": "2026-01-01T12:00:05Z", "completed_at": "2026-01-01T12:00:10Z"},
                            {"name": "Pytest", "started_at": "2026-01-01T12:00:10Z", "completed_at": "2026-01-01T12:00:35Z"},
                        ],
                    }
                ]
            }

        buf = io.StringIO()
        with patch.object(ci_audit, "run_gh", side_effect=fake_gh), redirect_stdout(buf):
            code = ci_audit.main(["--forge", "github", "--repo", "o/r", "--workflow", "CI", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["forge"], "github")
        self.assertEqual(payload["jobs"][0]["setup_avg"], 5.0)
        self.assertEqual(payload["jobs"][0]["work_avg"], 25.0)

        with patch.object(ci_audit.subprocess, "run", side_effect=FileNotFoundError("gh")):
            with self.assertRaises(SystemExit) as ctx:
                ci_audit.run_gh(["run", "list"])
            self.assertIn("not found on PATH", str(ctx.exception))

        # Empty `gh repo view` stdout fails cleanly instead of querying repos//actions
        import subprocess as _sub

        with patch.object(ci_audit, "_run_cli", return_value=_sub.CompletedProcess(["gh"], 0, "  \n", "")):
            with self.assertRaises(SystemExit) as ctx:
                ci_audit.resolve_repo(None)
            self.assertIn("unable to determine GitHub repository", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
