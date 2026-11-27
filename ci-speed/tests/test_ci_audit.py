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

    def test_none_stays_none(self) -> None:
        self.assertIsNone(ci_audit.parse_time(None))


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
        self.assertIn("untraced", buf.getvalue())
        self.assertIn("      -", buf.getvalue())

    def test_empty_input_is_empty(self) -> None:
        summary = ci_audit.summarize({"jobs": {}, "steps": {}})
        self.assertEqual(summary["jobs"], [])
        self.assertEqual(summary["slowest_steps"], [])


class SetupPatternTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pattern = re.compile(ci_audit.DEFAULT_SETUP_PATTERN, re.IGNORECASE)

    def test_counts_known_setup_steps(self) -> None:
        for name in ("Set up job", "Run actions/checkout@abc", "Install dependencies", "cache restore"):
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


if __name__ == "__main__":
    unittest.main()
