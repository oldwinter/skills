"""Tests for the GitHub loop's event watcher: no gh, no network, no sleeps.

The watcher's only outside dependency is the module-level ``RUNNER``, so every
test installs a fake that answers ``gh api`` from a route table and records the
calls it was asked to make. The recording is what proves the trust boundary: a
PR by someone else is answered from one endpoint and nothing else is read.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "watch-prs.py"

spec = importlib.util.spec_from_file_location("watch_prs", SCRIPT)
assert spec is not None and spec.loader is not None
watch_prs = importlib.util.module_from_spec(spec)
sys.modules["watch_prs"] = watch_prs
spec.loader.exec_module(watch_prs)

OWNER = "loopowner"
PR = "repos/acme/app/pulls/1"
HEAD = "abc1234567890"


class Result:
    """The part of subprocess.CompletedProcess the watcher uses."""

    def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeGh:
    """A stand-in for RUNNER. Routes are keyed by api path without its query."""

    def __init__(self, routes=None, login: str = OWNER, login_error: str | None = None) -> None:
        self.routes = dict(routes or {})
        self.login = login
        self.login_error = login_error
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> Result:
        self.calls.append(list(argv))
        if argv[:2] == ["api", "user"]:
            if self.login_error is not None:
                return Result(1, "", self.login_error)
            return Result(0, self.login)
        path = argv[1] if len(argv) > 1 else ""
        key = path.split("?", 1)[0]
        if key not in self.routes:
            return Result(1, "", f"gh: Not Found (HTTP 404) {path}")
        route = self.routes[key]
        if isinstance(route, Exception):
            raise route
        return Result(0, json.dumps(route))

    def paths(self) -> list[str]:
        """Every PR endpoint read, in order. The login call is not a PR read."""
        return [
            call[1].split("?", 1)[0]
            for call in self.calls
            if call[:1] == ["api"] and call[1:2] != ["user"]
        ]


def pr_payload(author: str = OWNER, state: str = "open", merged: bool = False) -> dict:
    return {
        "number": 1,
        "state": state,
        "merged": merged,
        "user": {"login": author, "type": "User"},
        "head": {"sha": HEAD},
        "base": {"ref": "main"},
    }


def commits(*authors: tuple[str, str]) -> list[dict]:
    return [
        {"sha": sha, "author": {"login": login}, "commit": {"author": {"name": login}}}
        for login, sha in authors
    ]


def runs(*items: tuple[str, str]) -> dict:
    return {
        "check_runs": [
            {"name": name, "status": "completed", "conclusion": conclusion}
            for name, conclusion in items
        ]
    }


class WatchPrsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        self._original_runner = watch_prs.RUNNER

    def tearDown(self) -> None:
        watch_prs.RUNNER = self._original_runner
        self.tmp.cleanup()

    def install(self, routes=None, login: str = OWNER, login_error: str | None = None) -> FakeGh:
        fake = FakeGh(routes, login=login, login_error=login_error)
        watch_prs.RUNNER = fake
        return fake

    def watch(self, repo: str = "acme/app", number: int = 1) -> None:
        (self.state / "watch.json").write_text(
            json.dumps([{"repo": repo, "number": number}]), encoding="utf-8"
        )

    def run_once(self, extra: list[str] | None = None) -> tuple[int, list[str]]:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = watch_prs.main(["--state", str(self.state), "--once", *(extra or [])])
        return code, [line for line in buffer.getvalue().splitlines() if line]

    def base_routes(self, **overrides) -> dict:
        """A followed PR whose checks are still running, so the first pass is quiet."""
        routes = {
            PR: pr_payload(),
            f"{PR}/commits": commits((OWNER, HEAD)),
            f"repos/acme/app/commits/{HEAD}/check-runs": {
                "check_runs": [{"name": "build", "status": "in_progress", "conclusion": None}]
            },
            f"repos/acme/app/commits/{HEAD}/status": {"statuses": []},
            f"{PR}/reviews": [],
            f"{PR}/comments": [],
            "repos/acme/app/issues/1/comments": [],
        }
        routes.update(overrides)
        return routes

    # -- first pass ---------------------------------------------------------

    def test_first_pass_records_without_reporting(self) -> None:
        """The tick that added the PR already knows its current state."""
        self.watch()
        self.install(
            self.base_routes(
                **{
                    f"{PR}/reviews": [
                        {
                            "id": 7,
                            "user": {"login": "coderabbitai[bot]", "type": "Bot"},
                            "state": "COMMENTED",
                        }
                    ]
                }
            )
        )
        code, lines = self.run_once()
        self.assertEqual(code, 0)
        self.assertEqual(lines, [])
        seen = json.loads((self.state / "watch-seen.json").read_text(encoding="utf-8"))
        self.assertEqual(seen["acme/app#1"]["ids"], ["REVIEW:7"])
        self.assertTrue(seen["acme/app#1"]["init"])

    # -- checks -------------------------------------------------------------

    def test_ci_done_green(self) -> None:
        self.watch()
        self.install(self.base_routes())
        self.run_once()  # first pass: still running
        self.install(self.base_routes(**{f"repos/acme/app/commits/{HEAD}/check-runs": runs(("build", "success"))}))
        code, lines = self.run_once()
        self.assertEqual(code, 0)
        self.assertEqual(lines, [f"CI_DONE acme/app#1 head={HEAD[:9]} green"])

    def test_ci_done_red_names_failing_and_skipped_checks(self) -> None:
        self.watch()
        self.install(self.base_routes())
        self.run_once()
        self.install(
            self.base_routes(
                **{
                    f"repos/acme/app/commits/{HEAD}/check-runs": runs(
                        ("build", "success"), ("unit", "failure"), ("android-e2e", "skipped")
                    )
                }
            )
        )
        _, lines = self.run_once()
        self.assertEqual(
            lines,
            [f"CI_DONE acme/app#1 head={HEAD[:9]} red unit skipped=android-e2e"],
        )

    def test_ci_done_waits_until_every_check_is_completed(self) -> None:
        self.watch()
        self.install(self.base_routes())
        self.run_once()
        self.install(
            self.base_routes(
                **{
                    f"repos/acme/app/commits/{HEAD}/check-runs": {
                        "check_runs": [
                            {"name": "build", "status": "completed", "conclusion": "success"},
                            {"name": "e2e", "status": "in_progress", "conclusion": None},
                        ]
                    }
                }
            )
        )
        _, lines = self.run_once()
        self.assertEqual(lines, [])

    def test_ci_done_reemits_on_rerun_and_never_labels_all_skipped_green(self) -> None:
        self.watch()
        self.install(self.base_routes())
        self.run_once()

        # All-skipped runs emit 'skipped', never 'green'
        self.install(
            self.base_routes(
                **{f"repos/acme/app/commits/{HEAD}/check-runs": runs(("build", "skipped"), ("e2e", "skipped"))}
            )
        )
        _, lines = self.run_once()
        self.assertEqual(lines, [f"CI_DONE acme/app#1 head={HEAD[:9]} skipped"])

        # Same head rerun with a failing then passing check run re-emits CI_DONE
        self.install(
            self.base_routes(
                **{
                    f"repos/acme/app/commits/{HEAD}/check-runs": {
                        "check_runs": [{"id": 10, "name": "build", "status": "completed", "conclusion": "failure"}]
                    }
                }
            )
        )
        _, red_lines = self.run_once()
        self.assertEqual(red_lines, [f"CI_DONE acme/app#1 head={HEAD[:9]} red build"])

        self.install(
            self.base_routes(
                **{
                    f"repos/acme/app/commits/{HEAD}/check-runs": {
                        "check_runs": [{"id": 11, "name": "build", "status": "completed", "conclusion": "success"}]
                    }
                }
            )
        )
        _, green_lines = self.run_once()
        self.assertEqual(green_lines, [f"CI_DONE acme/app#1 head={HEAD[:9]} green"])

    def test_foreign_commit_paginates_past_100_commits_and_fails_closed_if_truncated(self) -> None:
        self.watch()
        page1 = commits(*[(OWNER, f"aaa{i:06d}") for i in range(100)])
        page2 = commits(("intruder", "deadbeef999"))
        routes = self.base_routes(**{PR: {**pr_payload(), "commits": 101}})

        class PagedGh(FakeGh):
            def __call__(self, argv: list[str]) -> Result:
                self.calls.append(list(argv))
                if argv[:2] == ["api", "user"]:
                    return Result(0, self.login)
                path = argv[1] if len(argv) > 1 else ""
                if f"{PR}/commits" in path:
                    if "page=2" in path:
                        return Result(0, json.dumps(page2))
                    return Result(0, json.dumps(page1))
                return super().__call__(argv)

        watch_prs.RUNNER = PagedGh(routes)
        _, lines = self.run_once()
        self.assertEqual(lines, ["FOREIGN_COMMIT acme/app#1 deadbeef9 by intruder"])

        # Declared commit count > fetched commits fails closed with WATCH_ERROR
        self.install(self.base_routes(**{PR: {**pr_payload(), "commits": 150}}))
        _, err_lines = self.run_once()
        self.assertEqual(len(err_lines), 1)
        self.assertIn("incomplete commit list", err_lines[0])

    def test_coderabbit_status_is_a_separate_event(self) -> None:
        """CodeRabbit reports a commit status, not a check run."""
        self.watch()
        self.install(self.base_routes())
        self.run_once()
        self.install(
            self.base_routes(
                **{
                    f"repos/acme/app/commits/{HEAD}/status": {
                        "statuses": [
                            {
                                "context": "CodeRabbit",
                                "state": "success",
                                "description": "Review completed",
                            },
                            {"context": "ci/other", "state": "failure", "description": "ignored"},
                        ]
                    }
                }
            )
        )
        _, lines = self.run_once()
        self.assertEqual(
            lines,
            [f"CODERABBIT_DONE acme/app#1 head={HEAD[:9]} success: Review completed"],
        )

    # -- reviews and comments ----------------------------------------------

    def test_trusted_and_untrusted_review_comment_and_comment(self) -> None:
        self.watch()
        self.install(self.base_routes())
        self.run_once()
        self.install(
            self.base_routes(
                **{
                    f"{PR}/reviews": [
                        {
                            "id": 11,
                            "user": {"login": "coderabbitai[bot]", "type": "Bot"},
                            "state": "CHANGES_REQUESTED",
                        },
                        {
                            "id": 12,
                            "user": {"login": "passerby", "type": "User"},
                            "state": "APPROVED",
                        },
                        {"id": 13, "user": {"login": OWNER, "type": "User"}, "state": "COMMENTED"},
                    ],
                    f"{PR}/comments": [
                        {
                            "id": 21,
                            "user": {"login": "coderabbitai[bot]", "type": "Bot"},
                            "path": "src/main.ts",
                        }
                    ],
                    "repos/acme/app/issues/1/comments": [
                        {"id": 31, "user": {"login": "passerby", "type": "User"}}
                    ],
                }
            )
        )
        _, lines = self.run_once()
        self.assertEqual(
            lines,
            [
                "REVIEW acme/app#1 trusted by coderabbitai[bot] CHANGES_REQUESTED",
                "REVIEW acme/app#1 untrusted by passerby APPROVED",
                "REVIEW_COMMENT acme/app#1 trusted by coderabbitai[bot] src/main.ts",
                "COMMENT acme/app#1 untrusted by passerby",
            ],
        )

    def test_an_event_is_reported_once(self) -> None:
        self.watch()
        self.install(self.base_routes())
        self.run_once()
        routes = self.base_routes(
            **{
                f"{PR}/reviews": [
                    {
                        "id": 11,
                        "user": {"login": "coderabbitai[bot]", "type": "Bot"},
                        "state": "COMMENTED",
                    }
                ]
            }
        )
        self.install(routes)
        _, first = self.run_once()
        self.install(routes)
        _, second = self.run_once()
        self.assertEqual(first, ["REVIEW acme/app#1 trusted by coderabbitai[bot] COMMENTED"])
        self.assertEqual(second, [])

    def test_trusted_logins_are_configurable(self) -> None:
        self.watch()
        self.install(self.base_routes())
        self.run_once()
        self.install(
            self.base_routes(
                **{
                    "repos/acme/app/issues/1/comments": [
                        {"id": 31, "user": {"login": "reviewbot[bot]", "type": "Bot"}}
                    ]
                }
            )
        )
        _, lines = self.run_once(["--trusted-login", "reviewbot[bot]"])
        self.assertEqual(lines, ["COMMENT acme/app#1 trusted by reviewbot[bot]"])

    # -- commits, state, foreign PRs ---------------------------------------

    def test_foreign_commit(self) -> None:
        self.watch()
        self.install(self.base_routes())
        self.run_once()
        fake = self.install(
            self.base_routes(**{f"{PR}/commits": commits((OWNER, HEAD), ("driveby", "deadbeef1234"))})
        )
        _, lines = self.run_once()
        self.assertEqual(lines, ["FOREIGN_COMMIT acme/app#1 deadbeef1 by driveby"])
        # Trust boundary: after FOREIGN_COMMIT, stop querying checks/reviews/comments on that PR
        self.assertEqual(fake.paths(), [PR, f"{PR}/commits"])

    def test_closed_merged(self) -> None:
        self.watch()
        self.install(self.base_routes())
        self.run_once()
        self.install(self.base_routes(**{PR: pr_payload(state="closed", merged=True)}))
        _, lines = self.run_once()
        self.assertEqual(lines, ["CLOSED acme/app#1 merged=true"])

    def test_closed_without_merge_reads_no_checks(self) -> None:
        self.watch()
        fake = self.install(self.base_routes(**{PR: pr_payload(state="closed", merged=False)}))
        _, lines = self.run_once()
        self.assertEqual(lines, ["CLOSED acme/app#1 merged=false"])
        self.assertNotIn(f"repos/acme/app/commits/{HEAD}/check-runs", fake.paths())

    def test_foreign_pr_is_skipped_without_reading_anything_else(self) -> None:
        """The trust boundary, asserted on the calls that were made."""
        self.watch()
        fake = self.install(self.base_routes(**{PR: pr_payload(author="stranger")}))
        code, lines = self.run_once()
        self.assertEqual(code, 0)
        self.assertEqual(lines, ["SKIPPED_NOT_OWNER acme/app#1 by stranger"])
        self.assertEqual(fake.paths(), [PR])

        # A second pass stays quiet, and still reads nothing else.
        fake.calls.clear()
        _, again = self.run_once()
        self.assertEqual(again, [])
        self.assertEqual(fake.paths(), [PR])

    def test_foreign_pr_that_is_closed_is_still_skipped(self) -> None:
        self.watch()
        fake = self.install(
            self.base_routes(**{PR: pr_payload(author="stranger", state="closed", merged=True)})
        )
        _, lines = self.run_once()
        self.assertEqual(lines, ["SKIPPED_NOT_OWNER acme/app#1 by stranger"])
        self.assertEqual(fake.paths(), [PR])

    # -- failures -----------------------------------------------------------

    def test_unreadable_login_errors_and_exits_1(self) -> None:
        self.watch()
        self.install(self.base_routes(), login_error="gh: not logged in to any hosts")
        code, lines = self.run_once()
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("WATCH_ERROR cannot read the gh login:"), lines)
        self.assertIn("not logged in", lines[0])

    def test_empty_login_errors_and_exits_1(self) -> None:
        self.watch()
        self.install(self.base_routes(), login="")
        code, lines = self.run_once()
        self.assertEqual(code, 1)
        self.assertEqual(lines, ["WATCH_ERROR cannot read the gh login: empty login"])

    def test_a_failing_pr_reports_watch_error_and_the_others_still_run(self) -> None:
        (self.state / "watch.json").write_text(
            json.dumps([{"repo": "acme/app", "number": 1}, {"repo": "acme/app", "number": 2}]),
            encoding="utf-8",
        )
        routes = self.base_routes()
        routes["repos/acme/app/pulls/2"] = RuntimeError("boom")
        self.install(routes)
        code, lines = self.run_once()
        self.assertEqual(code, 0)
        self.assertEqual(lines, ["WATCH_ERROR acme/app#2 boom"])

    def test_no_state_directory_is_an_error(self) -> None:
        empty = Path(self.tmp.name) / "nowhere"
        empty.mkdir()
        previous_state = os.environ.pop("LOOP_STATE", None)
        previous_cwd = Path.cwd()
        try:
            os.chdir(empty)
            self.assertIsNone(watch_prs.resolve_state(None, Path.cwd()))
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = watch_prs.main(["--once"])
            lines = [line for line in buffer.getvalue().splitlines() if line]
        finally:
            os.chdir(previous_cwd)
            if previous_state is not None:
                os.environ["LOOP_STATE"] = previous_state
        self.assertEqual(code, 2)
        self.assertTrue(lines[0].startswith("WATCH_ERROR no state directory:"), lines)

    # -- plumbing -----------------------------------------------------------

    def test_missing_watch_list_is_quiet_and_creates_seen_state(self) -> None:
        self.install(self.base_routes())
        code, lines = self.run_once()
        self.assertEqual(code, 0)
        self.assertEqual(lines, [])
        self.assertEqual(json.loads((self.state / "watch-seen.json").read_text(encoding="utf-8")), {})

    def test_state_defaults_to_loop_state_env(self) -> None:
        self.watch()
        self.install(self.base_routes())
        empty = Path(self.tmp.name) / "no-config"
        empty.mkdir()
        previous = os.environ.get("LOOP_STATE")
        previous_cwd = Path.cwd()
        os.environ["LOOP_STATE"] = str(self.state)
        try:
            os.chdir(empty)
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = watch_prs.main(["--once"])
        finally:
            os.chdir(previous_cwd)
            if previous is None:
                os.environ.pop("LOOP_STATE", None)
            else:
                os.environ["LOOP_STATE"] = previous
        self.assertEqual(code, 0)
        self.assertTrue((self.state / "watch-seen.json").is_file())

    def test_resolve_state_prefers_nearest_loop_config_over_env(self) -> None:
        project = Path(self.tmp.name) / "project"
        (project / "sub").mkdir(parents=True)
        (project / ".loop").mkdir()
        (project / ".loop" / "config.json").write_text(
            json.dumps({"stateDir": str(self.state)}), encoding="utf-8"
        )
        other = Path(self.tmp.name) / "ambient-state"
        previous_state = os.environ.get("LOOP_STATE")
        os.environ["LOOP_STATE"] = str(other)
        try:
            # Matches desk.py: --state > .loop/config.json stateDir > $LOOP_STATE
            self.assertEqual(watch_prs.resolve_state(None, project / "sub"), self.state)
            self.assertEqual(watch_prs.resolve_state(str(other), project / "sub"), other)
        finally:
            if previous_state is None:
                os.environ.pop("LOOP_STATE", None)
            else:
                os.environ["LOOP_STATE"] = previous_state

    def test_gh_json_surfaces_the_first_stderr_line(self) -> None:
        self.install(self.base_routes())
        with self.assertRaises(watch_prs.GhError) as caught:
            watch_prs.gh_json("repos/acme/app/pulls/99")
        self.assertEqual(
            str(caught.exception),
            "gh api repos/acme/app/pulls/99: gh: Not Found (HTTP 404) repos/acme/app/pulls/99",
        )

    def test_a_watch_list_with_a_utf8_bom_is_read(self) -> None:
        """A hand-edited state file on Windows often carries a BOM."""
        (self.state / "watch.json").write_text(
            json.dumps([{"repo": "acme/app", "number": 1}]), encoding="utf-8-sig"
        )
        self.install(self.base_routes(**{PR: pr_payload(author="stranger")}))
        code, lines = self.run_once()
        self.assertEqual(code, 0)
        self.assertEqual(lines, ["SKIPPED_NOT_OWNER acme/app#1 by stranger"])

    def test_a_corrupt_watch_list_is_an_error_not_silence(self) -> None:
        (self.state / "watch.json").write_text('{"repo": "acme/app", ', encoding="utf-8")
        self.install(self.base_routes())
        code, lines = self.run_once()
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("WATCH_ERROR "), lines)
        self.assertIn("unreadable JSON", lines[0])

    def test_a_corrupt_dedupe_file_is_an_error_not_silence(self) -> None:
        self.watch()
        (self.state / "watch-seen.json").write_text("not json at all", encoding="utf-8")
        self.install(self.base_routes())
        code, lines = self.run_once()
        self.assertEqual(code, 1)
        self.assertIn("unreadable JSON", lines[0])

    def test_a_wrong_shaped_watch_list_is_an_error(self) -> None:
        (self.state / "watch.json").write_text('{"repo": "acme/app"}', encoding="utf-8")
        self.install(self.base_routes())
        code, lines = self.run_once()
        self.assertEqual(code, 1)
        self.assertTrue(lines[0].startswith("WATCH_ERROR "), lines)
        self.assertIn("expected a list", lines[0])

    def test_module_import_does_not_need_gh(self) -> None:
        self.assertIs(watch_prs.RUNNER, watch_prs.default_runner)

    def test_multiple_status_contexts_do_not_collide(self) -> None:
        self.watch()
        self.install(self.base_routes())
        self.run_once(["--status-context", "BotA", "--status-context", "BotB"])
        self.install(
            self.base_routes(
                **{
                    f"repos/acme/app/commits/{HEAD}/status": {
                        "statuses": [
                            {"context": "BotA", "state": "success", "description": "A done"},
                            {"context": "BotB", "state": "success", "description": "B done"},
                        ]
                    }
                }
            )
        )
        _, lines = self.run_once(["--status-context", "BotA", "--status-context", "BotB"])
        self.assertEqual(len(lines), 2)
        self.assertIn("A done", lines[0])
        self.assertIn("B done", lines[1])

    def test_trusted_logins_read_from_loop_config(self) -> None:
        project = Path(self.tmp.name) / "cfgproj"
        (project / ".loop").mkdir(parents=True)
        (project / ".loop" / "config.json").write_text(
            json.dumps({"stateDir": str(self.state), "trustedLogins": ["maintainer-a", "reviewbot[bot]"]}),
            encoding="utf-8",
        )
        prev = os.environ.pop("WATCH_TRUSTED_LOGINS", None)
        try:
            self.assertEqual(
                watch_prs.resolve_trusted_logins(None, project),
                ("maintainer-a", "reviewbot[bot]"),
            )
            # Explicit empty trustedLogins must opt out rather than falling back to defaults
            (project / ".loop" / "config.json").write_text(
                json.dumps({"stateDir": str(self.state), "trustedLogins": []}),
                encoding="utf-8",
            )
            self.assertEqual(watch_prs.resolve_trusted_logins(None, project), ())
        finally:
            if prev is not None:
                os.environ["WATCH_TRUSTED_LOGINS"] = prev

    def test_malformed_watch_entries_report_watch_error_without_calling_gh(self) -> None:
        (self.state / "watch.json").write_text(
            json.dumps(
                [
                    123,
                    {"repo": None, "number": 1},
                    {"repo": "bad/repo/extra", "number": 1},
                    {"repo": "../..", "number": 1},
                    {"repo": "owner/..", "number": 1},
                    {"repo": "./repo", "number": 1},
                ]
            ),
            encoding="utf-8",
        )
        fake = self.install(self.base_routes())
        code, lines = self.run_once()
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 6)
        self.assertTrue(all(line.startswith("WATCH_ERROR") for line in lines))
        self.assertEqual(fake.paths(), [])
        self.assertIsNotNone(watch_prs.loop_common.REPO_NAME_RE.fullmatch("owner/.github"))

    def test_wrong_shaped_seen_file_names_watch_seen_json(self) -> None:
        self.watch()
        (self.state / "watch-seen.json").write_text("[]", encoding="utf-8")
        self.install(self.base_routes())
        code, lines = self.run_once()
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1)
        self.assertIn("watch-seen.json", lines[0])

    def test_corrupt_loop_config_errors_instead_of_silently_weakening_trust(self) -> None:
        project = Path(self.tmp.name) / "badcfg"
        (project / ".loop").mkdir(parents=True)
        (project / ".loop" / "config.json").write_text("{corrupt", encoding="utf-8")
        prev_cwd = Path.cwd()
        try:
            os.chdir(project)
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = watch_prs.main(["--once"])
            lines = [line for line in buffer.getvalue().splitlines() if line]
        finally:
            os.chdir(prev_cwd)
        self.assertEqual(code, 2)
        self.assertTrue(lines[0].startswith("WATCH_ERROR invalid .loop/config.json:"), lines)

    def test_invalid_interval_and_multiline_status_sanitization(self) -> None:
        self.watch()
        self.install(self.base_routes())
        for bad_interval in ("0", "-1", "nan", "inf"):
            code, lines = self.run_once(["--interval", bad_interval])
            self.assertEqual(code, 2, bad_interval)
            self.assertTrue(
                lines[0].startswith("WATCH_ERROR interval must be a positive finite number"),
                (bad_interval, lines),
            )

        self.run_once()
        self.install(
            self.base_routes(
                **{
                    f"repos/acme/app/commits/{HEAD}/status": {
                        "statuses": [
                            {
                                "context": "CodeRabbit",
                                "state": "success",
                                "description": "Line 1\nLine 2\r\nLine 3",
                            }
                        ]
                    }
                }
            )
        )
        code, lines = self.run_once()
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 1)
        self.assertIn("Line 1 Line 2 Line 3", lines[0])

    def test_default_runner_uses_utf8_and_wraps_oserror_as_gh_error(self) -> None:
        from unittest import mock

        captured: dict = {}

        def fake_run(argv, **kwargs):
            captured.update(kwargs)
            return Result(0, "ok")

        with mock.patch.object(watch_prs.subprocess, "run", fake_run):
            watch_prs.default_runner(["api", "user"])
        self.assertEqual(captured.get("encoding"), "utf-8")
        self.assertEqual(captured.get("errors"), "replace")

        with mock.patch.object(watch_prs.subprocess, "run", side_effect=FileNotFoundError("gh")):
            with self.assertRaises(watch_prs.GhError):
                watch_prs.default_runner(["api", "user"])

    def test_unlinked_commit_with_spoofed_owner_git_name_is_foreign(self) -> None:
        """Trust boundary: git author.name spoofing owner login without API author.login must fail closed."""
        self.watch()
        self.install(self.base_routes())
        self.run_once()
        spoofed = [
            {"sha": HEAD, "author": {"login": OWNER}, "commit": {"author": {"name": OWNER}}},
            {"sha": "badc0ffee1234", "author": None, "commit": {"author": {"name": OWNER}}},
        ]
        fake = self.install(self.base_routes(**{f"{PR}/commits": spoofed}))
        code, lines = self.run_once()
        self.assertEqual(code, 0)
        self.assertEqual(lines, [f"FOREIGN_COMMIT acme/app#1 badc0ffee by {OWNER}"])
        self.assertEqual(fake.paths(), [PR, f"{PR}/commits"])

    def test_unexpected_api_payload_shapes_emit_watch_error(self) -> None:
        self.watch()
        self.install(self.base_routes(**{PR: ["not", "an", "object"]}))
        code, lines = self.run_once()
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 1)
        self.assertIn("WATCH_ERROR acme/app#1", lines[0])
        self.assertIn("expected JSON object", lines[0])

        self.install(self.base_routes(**{f"{PR}/commits": {"message": "unexpected dict"}}))
        code, lines = self.run_once()
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 1)
        self.assertIn("WATCH_ERROR acme/app#1", lines[0])
        self.assertIn("expected JSON array", lines[0])

    def test_malformed_commits_and_error_dicts_fail_closed(self) -> None:
        self.watch()
        # Non-dict or null commit entries must fail closed before polling downstream endpoints.
        for bad_commits, expected_text in (
            ([None, {"sha": HEAD, "author": {"login": OWNER}}], "expected commit object"),
            (["junk", {"sha": HEAD, "author": {"login": OWNER}}], "expected commit object"),
            (None, "expected JSON array"),
        ):
            with self.subTest(bad_commits=bad_commits):
                fake = self.install(self.base_routes(**{f"{PR}/commits": bad_commits}))
                code, lines = self.run_once()
                self.assertEqual(code, 0)
                self.assertEqual(len(lines), 1)
                self.assertIn("WATCH_ERROR acme/app#1", lines[0])
                self.assertIn(expected_text, lines[0])
                self.assertEqual(fake.paths(), [PR, f"{PR}/commits"])

        # Error dicts or null lists on check-runs/status must surface as WATCH_ERROR instead of silent [].
        checks_url = f"repos/acme/app/commits/{HEAD}/check-runs"
        status_url = f"repos/acme/app/commits/{HEAD}/status"
        for route_url, payload, expected_text in (
            (checks_url, {"message": "API rate limit exceeded"}, "API rate limit exceeded"),
            (checks_url, {"check_runs": None}, "expected JSON array at 'check_runs'"),
            (checks_url, {"check_runs": [None]}, "expected check_run object"),
            (status_url, {"message": "API rate limit exceeded"}, "API rate limit exceeded"),
            (status_url, {"statuses": None}, "expected JSON array at 'statuses'"),
            (status_url, {"statuses": ["bad"]}, "expected status object"),
        ):
            with self.subTest(route_url=route_url, payload=payload):
                self.install(self.base_routes(**{route_url: payload}))
                code, lines = self.run_once()
                self.assertEqual(code, 0)
                self.assertEqual(len(lines), 1)
                self.assertIn("WATCH_ERROR acme/app#1", lines[0])
                self.assertIn(expected_text, lines[0])


if __name__ == "__main__":
    unittest.main()
