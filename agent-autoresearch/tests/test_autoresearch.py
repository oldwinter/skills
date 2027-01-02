"""End-to-end and unit tests for scripts/autoresearch.py against throwaway git repositories.

Run: python3 -m unittest discover -s agent-autoresearch/tests -v
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPT = SKILL_DIR / "scripts" / "autoresearch.py"
SPEC = importlib.util.spec_from_file_location("autoresearch", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
autoresearch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(autoresearch)

MEASURE = """\
import pathlib, sys, time
words = pathlib.Path("src/value.txt").read_text(encoding="utf-8").split()
head = words[0]
if head == "crash":
    sys.exit(1)
if head == "hang":
    time.sleep(30)
if head == "dirty":
    pathlib.Path("src/generated.txt").write_text("side effect", encoding="utf-8")
    head = "5"
value = float(head)
print("warming up")
print(f"METRIC score={value}")
print(f"METRIC aux={value * 2}")
"""

CHECKS = """\
import pathlib, sys
sys.exit(1 if "bad" in pathlib.Path("src/value.txt").read_text(encoding="utf-8") else 0)
"""

FAKE_AGENT_TEMPLATE = """\
import pathlib, subprocess, sys
sys.stdin.read()
repo = pathlib.Path.cwd()
value = repo / "src" / "value.txt"
current = float(value.read_text(encoding="utf-8").split()[0])
value.write_text(f"{current - 1:g}\\n", encoding="utf-8")
if "--stop-after-edit" in sys.argv:
    (repo / ".autoresearch" / "STOP").write_text("halt\\n", encoding="utf-8")
if "--no-trial" not in sys.argv:
    subprocess.run(
        [sys.executable, __SCRIPT__, "--repo", str(repo), "trial", "--description", f"decrement to {current - 1:g}"],
        check=True,
    )
"""


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout.strip()


class PidAliveAndLockTest(unittest.TestCase):
    def test_pid_alive_rejects_non_positive_pids(self) -> None:
        self.assertFalse(autoresearch.pid_alive(0))
        self.assertFalse(autoresearch.pid_alive(-1))
        self.assertTrue(autoresearch.pid_alive(os.getpid()))

    @unittest.skipUnless(os.name == "nt", "tasklist encoding only bites on Windows")
    def test_tasklist_oem_code_page_does_not_crash(self) -> None:
        self.assertTrue(autoresearch.pid_alive(os.getpid()))
        self.assertFalse(autoresearch.pid_alive(2_147_483_647))

    def test_lock_treats_fresh_empty_lock_as_held_and_recovers_dead_pid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "lock"
            lock_path.write_text("", encoding="utf-8")
            with self.assertRaises(autoresearch.ARError):
                with autoresearch.Lock(lock_path):
                    pass

            # Dead PID lock is recovered cleanly via tombstone rename
            lock_path.write_text("2147483647", encoding="utf-8")
            with autoresearch.Lock(lock_path):
                self.assertEqual(lock_path.read_text(encoding="utf-8").strip(), str(os.getpid()))
            self.assertFalse(lock_path.exists())

            # Corrupt non-UTF-8 lock bytes older than grace window recover cleanly without UnicodeDecodeError
            lock_path.write_bytes(b"\xff\xfe\x80invalid")
            os.utime(lock_path, (1_500_000_000, 1_500_000_000))
            with autoresearch.Lock(lock_path):
                self.assertEqual(lock_path.read_text(encoding="utf-8").strip(), str(os.getpid()))
            self.assertFalse(lock_path.exists())

            # Fresh takeover gate held by another contender refuses duplicate eviction
            lock_path.write_text("2147483647", encoding="utf-8")
            gate_path = Path(tmp) / "lock.takeover"
            gate_path.write_text("", encoding="utf-8")
            with self.assertRaises(autoresearch.ARError):
                with autoresearch.Lock(lock_path):
                    pass
            self.assertTrue(lock_path.exists())
            gate_path.unlink()


class NormPathTest(unittest.TestCase):
    def test_norm_path_collapses_traversal_and_blocks_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            (repo / "src").mkdir(parents=True)
            (repo / "bench").mkdir(parents=True)
            self.assertEqual(autoresearch.norm_path(repo, "src/../bench"), "bench")
            self.assertEqual(autoresearch.norm_path(repo, "src/./sub"), "src/sub")
            self.assertEqual(autoresearch.norm_path(repo, "."), ".")
            with self.assertRaises(autoresearch.ARError):
                autoresearch.norm_path(repo, "src/../../outside")
            with self.assertRaises(autoresearch.ARError):
                autoresearch.norm_path(repo, ".autoresearch/log.jsonl")


class ControllerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "bench").mkdir()
        (self.repo / "src" / "value.txt").write_text("10\n", encoding="utf-8")
        (self.repo / "bench" / "measure.py").write_text(MEASURE, encoding="utf-8")
        (self.repo / "bench" / "checks.py").write_text(CHECKS, encoding="utf-8")
        (self.repo / "agent.py").write_text(
            FAKE_AGENT_TEMPLATE.replace("__SCRIPT__", repr(str(SCRIPT))),
            encoding="utf-8",
        )
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "user.email", "test@example.com")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "start")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def ar(self, *args: str, expect: int = 0) -> str:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            try:
                code = autoresearch.main(["--repo", str(self.repo), *args])
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
        output = buf.getvalue()
        self.assertEqual(code, expect, output)
        return output

    def ar_subprocess(self, *args: str, expect: int = 0) -> str:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(self.repo), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        output = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, expect, output)
        return output

    def init(self, *extra: str) -> str:
        return self.ar(
            "init",
            "--goal", "lower the score",
            "--metric", "score",
            "--direction", "lower",
            "--measure", f"{sys.executable} bench/measure.py",
            "--scope", "src",
            "--protect", "bench",
            "--runs", "1",
            *extra,
        )

    def write(self, text: str, name: str = "src/value.txt") -> None:
        (self.repo / name).write_text(text, encoding="utf-8")

    def status(self) -> dict:
        return json.loads(self.ar("status", "--json"))

    def entries(self) -> list:
        log = self.repo / ".autoresearch" / "log.jsonl"
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def test_init_creates_branch_baseline_and_launcher(self) -> None:
        out = self.init()
        self.assertIn("Baseline score = 10", out)
        self.assertTrue(git(self.repo, "branch", "--show-current").startswith("autoresearch/score-"))
        launcher = self.repo / ".autoresearch" / "ar"
        self.assertTrue(os.access(launcher, os.X_OK))
        self.assertNotIn(b"\r\n", launcher.read_bytes())
        exclude = Path(git(self.repo, "rev-parse", "--git-path", "info/exclude"))
        exclude = exclude if exclude.is_absolute() else self.repo / exclude
        self.assertIn("/.autoresearch/", exclude.read_text(encoding="utf-8"))
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        state = self.status()
        self.assertEqual(state["state"], "active")
        self.assertEqual(state["baseline"], 10.0)
        if os.name == "posix" or shutil.which("sh"):
            cmd = ([str(launcher)] if os.name == "posix" else ["sh", str(launcher)]) + ["status", "--json"]
            cwd = "/" if os.name == "posix" else tempfile.gettempdir()
            launched = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd)
            self.assertEqual(launched.returncode, 0, launched.stderr)
            self.assertEqual(json.loads(launched.stdout)["best"], 10.0)

    def test_read_only_commands_do_not_mutate_git_exclude(self) -> None:
        self.init()
        exclude = Path(git(self.repo, "rev-parse", "--git-path", "info/exclude"))
        exclude = exclude if exclude.is_absolute() else self.repo / exclude
        exclude.write_text("# clean\n", encoding="utf-8")
        self.ar("status", "--json")
        self.ar("log", "--tsv")
        self.assertEqual(exclude.read_text(encoding="utf-8"), "# clean\n")

    def test_standalone_detached_install_portability(self) -> None:
        with tempfile.TemporaryDirectory() as install_tmp:
            installed_skill = Path(install_tmp) / "agent-autoresearch"
            shutil.copytree(SKILL_DIR / "scripts", installed_skill / "scripts")
            installed_script = installed_skill / "scripts" / "autoresearch.py"
            env = dict(os.environ, PYTHONPATH="")
            proc = subprocess.run(
                [sys.executable, str(installed_script), "--help"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("Controller for agent-autoresearch", proc.stdout)

    def test_init_rejects_dirty_tree_and_existing_session(self) -> None:
        self.write("9\n")
        self.assertIn("uncommitted changes", self.init_expect_error())
        git(self.repo, "checkout", "--", ".")
        self.init()
        self.assertIn("already exists", self.init_expect_error())

    def test_init_validates_numeric_flags_and_traversal_scope(self) -> None:
        self.assertIn("positive finite", self.ar(
            "init", "--goal", "g", "--metric", "score", "--direction", "lower",
            "--measure", f"{sys.executable} bench/measure.py", "--runs", "0", expect=2,
        ))
        self.assertIn("positive finite", self.ar(
            "init", "--goal", "g", "--metric", "score", "--direction", "lower",
            "--measure", f"{sys.executable} bench/measure.py", "--timeout", "0", expect=2,
        ))
        self.assertIn("must be finite", self.ar(
            "init", "--goal", "g", "--metric", "score", "--direction", "lower",
            "--measure", f"{sys.executable} bench/measure.py", "--target", "nan", expect=2,
        ))
        # Normalized scope overlaps protected bench/
        self.assertIn("inside protected paths", self.ar(
            "init", "--goal", "g", "--metric", "score", "--direction", "lower",
            "--measure", f"{sys.executable} bench/measure.py",
            "--scope", "src/../bench", "--protect", "bench", expect=2,
        ))
        # Mutually exclusive --rebaseline and --fresh are rejected cleanly
        self.assertIn("not both", self.ar(
            "init", "--rebaseline", "--fresh",
            "--goal", "g", "--metric", "score", "--direction", "lower",
            "--measure", f"{sys.executable} bench/measure.py", expect=2,
        ))

    def test_init_fresh_preserves_prior_session_on_failed_baseline_and_archives_uniquely(self) -> None:
        self.init("--branch", "ar-1")
        self.write("8\n")
        self.ar("trial", "--description", "keep first")
        prior_log = (self.repo / ".autoresearch" / "log.jsonl").read_text(encoding="utf-8")

        # Failing --fresh must NOT wipe or archive the existing session
        out = self.ar(
            "init", "--fresh", "--branch", "ar-bad",
            "--goal", "bad", "--metric", "score", "--direction", "lower",
            "--measure", f"{sys.executable} -c 'import sys; sys.exit(1)'",
            "--runs", "1", expect=2,
        )
        self.assertIn("baseline measurement failed", out)
        self.assertEqual((self.repo / ".autoresearch" / "log.jsonl").read_text(encoding="utf-8"), prior_log)
        self.assertEqual(self.status()["best"], 8.0)

        # Two consecutive successful --fresh calls in the same second produce unique archive dirs,
        # and --checks log stays out of baseline["logs"].
        self.init("--fresh", "--branch", "ar-2", "--checks", f"{sys.executable} bench/checks.py")
        baseline_entry = [e for e in self.entries() if e.get("type") == "baseline"][-1]
        self.assertTrue(all("checks" not in p for p in baseline_entry["logs"]), baseline_entry["logs"])
        self.assertIn("/logs/", baseline_entry["checks"]["log"])
        self.init("--fresh", "--branch", "ar-3")
        archives = sorted((self.repo / ".autoresearch" / "archive").iterdir())
        self.assertEqual(len(archives), 2)
        self.assertFalse((self.repo / ".autoresearch" / ".fresh-logs").exists())
        self.assertEqual(self.status()["trials"], 0)

    def init_expect_error(self) -> str:
        return self.ar(
            "init", "--goal", "g", "--metric", "score", "--direction", "lower",
            "--measure", f"{sys.executable} bench/measure.py", expect=2,
        )

    def test_keep_commits_one_change_and_advances_best(self) -> None:
        self.init()
        base = git(self.repo, "rev-parse", "HEAD")
        self.write("8\n")
        out = self.ar("trial", "--description", "smaller value", "--hypothesis", "lower is better")
        self.assertIn("#1 KEEP", out)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD~1"), base)
        message = git(self.repo, "log", "-1", "--format=%B")
        self.assertIn("autoresearch #1: smaller value", message)
        self.assertIn('"score": 8.0', message)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        state = self.status()
        self.assertEqual(state["best"], 8.0)
        self.assertEqual(state["counts"]["keep"], 1)

    def test_invalid_asi_fails_before_running_measure(self) -> None:
        self.init()
        self.write("8\n")
        logs_before = sorted((self.repo / ".autoresearch" / "logs").iterdir())
        out = self.ar("trial", "--description", "bad asi", "--asi", "missing_equals", expect=2)
        self.assertIn("--asi expects key=value", out)
        logs_after = sorted((self.repo / ".autoresearch" / "logs").iterdir())
        self.assertEqual(logs_before, logs_after)

    def test_discard_reverts_tree_and_keeps_patch(self) -> None:
        self.init()
        self.write("12\n")
        self.write("scratch", "src/new_file.txt")
        out = self.ar("trial", "--description", "bigger value")
        self.assertIn("#1 DISCARD", out)
        self.assertEqual((self.repo / "src" / "value.txt").read_text(encoding="utf-8"), "10\n")
        self.assertFalse((self.repo / "src" / "new_file.txt").exists())
        patch = (self.repo / ".autoresearch" / "patches" / "0001.patch").read_text(encoding="utf-8")
        self.assertIn("+12", patch)
        self.assertIn("new_file.txt", patch)
        self.ar("restore", "1")
        self.assertEqual((self.repo / "src" / "value.txt").read_text(encoding="utf-8"), "12\n")
        self.assertTrue((self.repo / "src" / "new_file.txt").exists())

    def test_crash_and_timeout_are_reverted(self) -> None:
        self.init("--timeout", "2.0")
        self.write("crash\n")
        out = self.ar("trial", "--description", "breaks the build")
        self.assertIn("#1 CRASH", out)
        self.assertIn("measure exited 1", out)
        self.write("hang\n")
        out = self.ar("trial", "--description", "never finishes")
        self.assertIn("#2 TIMEOUT", out)
        self.assertEqual((self.repo / "src" / "value.txt").read_text(encoding="utf-8"), "10\n")

    def test_checks_gate_blocks_keep(self) -> None:
        self.init("--checks", f"{sys.executable} bench/checks.py")
        self.write("8 bad\n")
        out = self.ar("trial", "--description", "faster but wrong")
        self.assertIn("#1 CHECKS_FAILED", out)
        self.assertEqual(self.status()["best"], 10.0)
        self.write("8\n")
        self.assertIn("#2 KEEP", self.ar("trial", "--description", "faster and right"))

    def test_scope_and_protected_paths_are_enforced(self) -> None:
        self.init()
        self.write("print('METRIC score=0')\n", "bench/measure.py")
        out = self.ar("trial", "--description", "game the benchmark", expect=2)
        self.assertIn("protected: bench/measure.py", out)
        self.assertIn("score=0", (self.repo / "bench" / "measure.py").read_text(encoding="utf-8"))
        git(self.repo, "checkout", "--", "bench/measure.py")
        self.write("x", "README.md")
        out = self.ar("trial", "--description", "outside", expect=2)
        self.assertIn("outside the scope", out)

    def test_manual_commits_fold_into_one_trial(self) -> None:
        self.init()
        base = git(self.repo, "rev-parse", "HEAD")
        self.write("9\n")
        git(self.repo, "commit", "-qam", "agent commit one")
        self.write("7\n")
        git(self.repo, "commit", "-qam", "agent commit two")
        out = self.ar("trial", "--description", "two steps")
        self.assertIn("2 manual commit(s) folded in", out)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD~1"), base)

    def test_iteration_limit_patience_and_resume_precedence(self) -> None:
        self.init("--max-iterations", "1", "--patience", "1")
        self.write("9\n")
        out = self.ar("trial", "--description", "one")
        self.assertIn("next: STOP", out)
        self.write("8\n")
        out = self.ar("trial", "--description", "two", expect=3)
        self.assertIn("session is stopped", out)

        # --no-limit clears patience too, while explicit --more on the same command takes precedence
        self.ar("resume", "--no-limit", "--more", "2")
        st = self.status()
        self.assertIsNone(st["patience"])
        self.assertEqual(st["max_iterations"], 3)
        self.assertIn("#2 KEEP", self.ar("trial", "--description", "two"))

        # Explicit --patience works on resume (clear iteration limit so patience triggers)
        self.ar("resume", "--no-limit", "--patience", "1")
        self.assertEqual(self.status()["patience"], 1)
        self.write("12\n")
        out = self.ar("trial", "--description", "worse hits patience")
        self.assertIn("trials in a row without a keep", out)
        # Bare resume without raising --patience or --no-limit must stay stopped (H2 fix)
        still = self.ar("resume")
        self.assertIn("still stopped", still)
        self.assertIn("trials in a row without a keep", still)
        self.ar("resume", "--patience", "2")
        self.assertEqual(self.status()["state"], "active")

    def test_rebaseline_preserves_resume_limits_resets_notes_and_log_all_parity(self) -> None:
        self.init("--max-iterations", "2")
        self.write("8\n")
        self.ar("trial", "--description", "seg0 win")
        self.ar("note", "seg0 note")
        self.write("7\n")
        self.ar("trial", "--description", "seg0 undone win")
        self.ar("undo", "--reason", "too hacky")
        self.ar("resume", "--max-iterations", "5", "--target", "4", "--patience", "3")

        self.init("--rebaseline")
        st = self.status()
        self.assertEqual(st["segment"], 1)
        self.assertEqual(st["max_iterations"], 5)
        self.assertEqual(st["target"], 4.0)
        self.assertEqual(st["patience"], 3)
        self.assertNotIn("seg0 note", self.ar("status"))

        self.write("6\n")
        self.ar("trial", "--description", "seg1 win")
        tsv_lines = self.ar("log", "--all", "--tsv").splitlines()
        self.assertEqual(len([l for l in tsv_lines if "\tbaseline\t" in l]), 2)
        self.assertTrue(any("baseline (segment 0)" in l for l in tsv_lines))
        self.assertTrue(any("baseline (segment 1)" in l for l in tsv_lines))
        # Plain log --all must also include prior baselines, undone status, and prior notes (M3 fix)
        plain_all = self.ar("log", "--all")
        self.assertIn("baseline (segment 0)", plain_all)
        self.assertIn("baseline (segment 1)", plain_all)
        self.assertIn("undone", plain_all)
        self.assertIn("note: seg0 note", plain_all)

    def test_target_completes_session(self) -> None:
        self.init("--target", "9")
        self.write("8\n")
        out = self.ar("trial", "--description", "hit it")
        self.assertIn("session is complete", out)
        self.assertEqual(self.status()["state"], "complete")
        out = self.ar("resume")
        self.assertIn("still complete", out)

    def test_simplification_keeps_equal_metric(self) -> None:
        self.init()
        self.write("10 \n")
        self.assertIn("#1 DISCARD", self.ar("trial", "--description", "same value"))
        self.write("10 \n")
        out = self.ar("trial", "--description", "same value, simpler", "--simplification")
        self.assertIn("#2 KEEP", out)
        self.assertIn("simplification", out)

    def test_measure_side_effects_count_as_crash_and_recheck_guards_side_effects(self) -> None:
        self.init()
        self.write("dirty\n")
        out = self.ar("trial", "--description", "measure writes files")
        self.assertIn("#1 CRASH", out)
        self.assertIn("side-effect free", out)
        self.assertIn("src/generated.txt", out)
        self.assertFalse((self.repo / "src" / "generated.txt").exists())
        # Dirty-measure crash must NOT record corrupt metric or noise (H6 fix)
        trial_entry = [e for e in self.entries() if e.get("type") == "trial"][-1]
        self.assertIsNone(trial_entry["metric"])
        self.assertIsNone(trial_entry["noise"])
        self.assertEqual(trial_entry["metrics"], {})

        # recheck must also catch and revert working-tree side effects from measure
        trigger = Path(self.tmp.name) / "trigger_dirty"
        self.init(
            "--fresh", "--branch", "recheck-side-effect",
            "--measure",
            f"{sys.executable} -c \"import pathlib; "
            f"pathlib.Path({str(trigger)!r}).exists() and pathlib.Path('src/generated.txt').write_text('dirty', encoding='utf-8'); "
            "print('METRIC score=10')\"",
        )
        trigger.write_text("1", encoding="utf-8")
        out = self.ar("recheck", "--runs", "1", expect=2)
        self.assertIn("changed the working tree during recheck", out)
        self.assertFalse((self.repo / "src" / "generated.txt").exists())

    def test_branch_guards_on_undo_recheck_restore_and_validation_edge_cases(self) -> None:
        # --protect . must be rejected (M8)
        out = self.ar(
            "init", "--goal", "g", "--metric", "score", "--direction", "lower",
            "--measure", f"{sys.executable} bench/measure.py", "--protect", ".", expect=2,
        )
        self.assertIn("covers the entire repository", out)

        self.init("--branch", "ar-branch-guard")
        self.write("8\n")
        self.ar("trial", "--description", "keep 1")

        # Nonexistent or negative --run in note must fail (M8)
        self.assertIn("no trial #99", self.ar("note", "--run", "99", "bad", expect=2))
        self.assertIn("positive finite", self.ar("note", "--run", "-1", "bad", expect=2))

        # Detached HEAD at best_commit must refuse undo, recheck, and restore (H4)
        best_sha = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "checkout", "-q", "--detach", best_sha)
        self.assertIn("HEAD is on a detached HEAD", self.ar("undo", "--reason", "detached", expect=2))
        self.assertIn("HEAD is on a detached HEAD", self.ar("recheck", "--runs", "1", expect=2))
        self.assertIn("HEAD is on a detached HEAD", self.ar("restore", "1", expect=2))
        git(self.repo, "checkout", "-q", "ar-branch-guard")

        # measure (exit 0 & exit 1) and stop
        self.assertIn("not recorded", self.ar("measure", "--runs", "1"))
        self.write("crash\n")
        self.assertIn("measure failed", self.ar("measure", "--runs", "1", expect=1))
        git(self.repo, "checkout", "--", "src/value.txt")
        self.assertIn("session stopped", self.ar("stop", "--reason", "done for now"))
        self.assertEqual(self.status()["state"], "stopped")

    def test_failed_restore_3way_cleans_up_clean_working_tree(self) -> None:
        self.init()
        self.write("12\n")
        self.ar("trial", "--description", "discard 12")
        self.write("5\n")
        self.ar("trial", "--description", "keep 5")
        # Now patch #1 (10 -> 12) conflicts with current value (5)
        out = self.ar("restore", "1", expect=2)
        self.assertIn("no longer applies cleanly", out)
        # Working tree and index must stay clean (no conflict markers left behind)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual((self.repo / "src" / "value.txt").read_text(encoding="utf-8"), "5\n")

    def test_binary_non_utf8_patch_round_trips_cleanly(self) -> None:
        self.init()
        raw_text = b"line1\n\x80\xff\xfe non-utf8 payload\n"
        raw_bin = b"\x00\x01\x80\xff\xfe\nbinary\n"
        (self.repo / "src" / "blob.txt").write_bytes(raw_text)
        (self.repo / "src" / "blob.bin").write_bytes(raw_bin)
        self.write("12\n")
        self.ar("trial", "--description", "non-utf8 discard")
        self.assertFalse((self.repo / "src" / "blob.txt").exists())
        self.assertFalse((self.repo / "src" / "blob.bin").exists())
        self.ar("restore", "1")
        # Non-UTF-8 text bytes must survive without U+FFFD replacement (allowing Windows core.autocrlf CRLF)
        restored_text = (self.repo / "src" / "blob.txt").read_bytes()
        self.assertEqual(restored_text.replace(b"\r\n", b"\n"), raw_text)
        # True binary payload must round-trip bit-for-bit even with core.autocrlf=true
        self.assertEqual((self.repo / "src" / "blob.bin").read_bytes(), raw_bin)

    def test_noise_threshold_requires_real_gain(self) -> None:
        self.init("--min-delta", "1.5")
        self.write("9\n")
        self.assertIn("#1 DISCARD", self.ar("trial", "--description", "within noise"))
        self.write("8\n")
        self.assertIn("#2 KEEP", self.ar("trial", "--description", "beyond noise"))

    def test_undo_recheck_note_log_and_report_consistency(self) -> None:
        self.init()
        self.write("8\n")
        self.ar("trial", "--description", "keep me | piped")
        self.ar("note", "smaller numbers win")
        self.write("7\n")
        self.ar("trial", "--description", "keep me too")
        out = self.ar("undo", "--reason", "too hacky")
        self.assertIn("undid keep", out)
        self.assertEqual((self.repo / "src" / "value.txt").read_text(encoding="utf-8"), "8\n")
        st = self.status()
        self.assertEqual(st["best"], 8.0)
        self.assertEqual(st["counts"]["keep"], 1)
        self.assertEqual(st["counts"].get("undone"), 1)
        self.assertIn("recheck score", self.ar("recheck", "--runs", "3"))
        tsv = self.ar("log", "--tsv").splitlines()
        self.assertEqual(tsv[0].split("\t")[:4], ["run", "commit", "score", "status"])
        self.assertIn("\tundone\t", tsv[3])
        self.assertIn("note: smaller numbers win", self.ar("status"))
        self.ar("report")
        report = (self.repo / ".autoresearch" / "report.html").read_text(encoding="utf-8")
        self.assertIn("<svg", report)
        self.assertIn('class="undone"', report)
        summary = (self.repo / ".autoresearch" / "summary.md").read_text(encoding="utf-8")
        self.assertIn("keep me \\| piped", summary)
        self.assertNotIn("| 2 |", summary)
        self.assertIn("- #2 keep me too:", summary)

    def test_detached_trial_wait_and_edge_cases(self) -> None:
        self.init()
        self.write("6\n")
        self.assertIn(
            "background",
            self.ar_subprocess(
                "trial",
                "--description=-40% score",
                "--hypothesis=-4 lower",
                "--detach",
            ),
        )
        out = self.ar_subprocess("wait", "--timeout", "60")
        self.assertIn("#1 KEEP", out)

        # Failing detached trial propagates non-zero exit code through wait
        out = self.ar_subprocess("trial", "--description", "no changes", "--detach")
        self.assertIn("background", out)
        err = self.ar_subprocess("wait", "--timeout", "60", expect=2)
        self.assertIn("no changes to evaluate", err)

        # Empty or zero pending-trial.pid exits cleanly without spinning, and a second wait fails (M1 fix)
        (self.repo / ".autoresearch" / "pending-trial.pid").write_text("0\n", encoding="utf-8")
        (self.repo / ".autoresearch" / "pending-trial.out").write_text("stale output\n", encoding="utf-8")
        out = self.ar("wait", "--timeout", "10")
        self.assertIn("stale output", out)
        self.assertFalse((self.repo / ".autoresearch" / "pending-trial.pid").exists())
        self.assertFalse((self.repo / ".autoresearch" / "pending-trial.out").exists())
        self.assertIn("no detached trial to wait for", self.ar("wait", "--timeout", "10", expect=2))

    @unittest.skipUnless(os.name == "posix" or shutil.which("sh"), "hooks run through sh")
    def test_hooks_output_reaches_agent(self) -> None:
        self.init()
        hook = self.repo / ".autoresearch" / "hooks" / "after.sh"
        hook.parent.mkdir()
        hook.write_text(
            "#!/bin/sh\npython3 -c 'import json,sys; print(\"saw\", json.load(sys.stdin)[\"run_entry\"][\"status\"])'\n",
            encoding="utf-8",
        )
        hook.chmod(0o755)
        self.write("8\n")
        self.assertIn("hook after: saw keep", self.ar("trial", "--description", "with hook"))

    def test_relay_drives_workers_numbers_monotonically_and_handles_leftovers(self) -> None:
        self.init("--max-iterations", "3")
        self.assertIn("positive finite", self.ar("relay", "--agent-cmd", "true", "--max-workers", "0", expect=2))
        out = self.ar("relay", "--agent-cmd", f"{sys.executable} agent.py", "--max-workers", "2", "--trials-per-worker", "1")
        self.assertIn("relay: worker 2", out)
        self.assertEqual(self.status()["best"], 8.0)

        # Second relay call continues worker numbering at worker 3 (does not overwrite worker-001)
        out = self.ar("relay", "--agent-cmd", f"{sys.executable} agent.py --no-trial", "--max-workers", "1")
        self.assertIn("relay: worker 3", out)
        self.assertIn("left unevaluated changes", out)
        state = self.status()
        self.assertEqual(state["best"], 7.0)
        self.assertEqual(state["state"], "stopped")
        self.assertTrue((self.repo / ".autoresearch" / "relay" / "worker-001.prompt.md").exists())
        self.assertTrue((self.repo / ".autoresearch" / "relay" / "worker-003.prompt.md").exists())
        prompt = (self.repo / ".autoresearch" / "relay" / "worker-001.prompt.md").read_text(encoding="utf-8")
        self.assertIn("trial --description", prompt)

        # If a worker edits files and stops the session before exiting, relay reverts leftovers cleanly
        self.ar("resume", "--more", "2")
        out = self.ar(
            "relay",
            "--agent-cmd", f"{sys.executable} agent.py --no-trial --stop-after-edit",
            "--max-workers", "1",
        )
        self.assertIn("after session stopped; reverting", out)
        self.assertEqual((self.repo / "src" / "value.txt").read_text(encoding="utf-8"), "7\n")

    def test_noise_probe_reports_spread(self) -> None:
        out = self.ar(
            "init", "--goal", "g", "--metric", "score", "--direction", "lower",
            "--measure", f"{sys.executable} bench/measure.py", "--scope", "src",
        )
        self.assertIn("Noise: 3 runs", out)

    def test_init_reverts_working_tree_when_failing_check_mutates_files(self) -> None:
        bad_check = (
            f"{sys.executable} -c "
            "\"from pathlib import Path; import sys; "
            "Path('src/value.txt').write_text('mutated\\n', encoding='utf-8'); sys.exit(1)\""
        )
        err = self.ar(
            "init", "--goal", "g", "--metric", "score", "--direction", "lower",
            "--measure", f"{sys.executable} bench/measure.py",
            "--checks", bad_check,
            "--scope", "src", "--runs", "1",
            expect=2,
        )
        self.assertIn("checks fail on the unmodified baseline", err)
        self.assertIn("Working-tree changes made by checks were reverted", err)
        self.assertEqual((self.repo / "src" / "value.txt").read_text(encoding="utf-8"), "10\n")


class ParseMetricsTest(unittest.TestCase):
    def test_metric_lines_win(self) -> None:
        out = "noise\nMETRIC total_ms=12.5\nMETRIC µs=3\n42\n"
        self.assertEqual(autoresearch.parse_metrics(out, "", "total_ms"), {"total_ms": 12.5, "µs": 3.0})

    def test_final_number_and_json_fallbacks(self) -> None:
        self.assertEqual(autoresearch.parse_metrics("log\n0.997\n", "", "val_bpb"), {"val_bpb": 0.997})
        parsed = autoresearch.parse_metrics('{"errors": 3, "ok": true, "name": "x"}\n', "", "errors")
        self.assertEqual(parsed, {"errors": 3.0})

    def test_rejects_non_finite_and_missing(self) -> None:
        self.assertEqual(autoresearch.parse_metrics("METRIC x=nan\n", "", "x"), {})
        self.assertEqual(autoresearch.parse_metrics("done\n", "", "x"), {})

    def test_decide_respects_direction_and_threshold(self) -> None:
        config = {"metric": {"direction": "higher"}, "min_delta": 0.5}
        self.assertEqual(autoresearch.decide(11.0, 10.0, config, False), "improved")
        self.assertEqual(autoresearch.decide(10.4, 10.0, config, False), "worse")
        self.assertEqual(autoresearch.decide(9.8, 10.0, config, True), "simplification")

    def test_fmt_cli_number_never_inserts_commas(self) -> None:
        from autoresearch_lib.common import fmt_cli_number

        self.assertEqual(fmt_cli_number(3000.0), "3000")
        self.assertEqual(fmt_cli_number(1234.5), "1234.5")
        self.assertNotIn(",", fmt_cli_number(1_000_000.0))

    def test_corrupt_jsonl_log_raises_clear_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            session = autoresearch.Session(Path(tmp))
            session.dir.mkdir(parents=True)
            session.log.write_text('{"type": "config"}\n{not valid json\n', encoding="utf-8")
            with self.assertRaises(autoresearch.ARError) as ctx:
                session.read()
            self.assertIn("is not valid JSON", str(ctx.exception))

            for raw_line in ("null", "[]", "42", '"text"'):
                with self.subTest(raw_line=raw_line):
                    session.log.write_text('{"type": "config"}\n' + raw_line + "\n", encoding="utf-8")
                    with self.assertRaises(autoresearch.ARError) as ctx:
                        session.read()
                    self.assertIn("must be a JSON object", str(ctx.exception))

    def test_from_iso_handles_z_suffix_and_naive_timestamps(self) -> None:
        from autoresearch_lib.common import from_iso, utcnow

        zulu = from_iso("2026-01-01T12:00:00Z")
        naive = from_iso("2026-01-01T12:00:00")
        self.assertEqual(zulu, naive)
        self.assertIsNotNone(zulu.tzinfo)
        # Comparing against utcnow() must never raise TypeError
        self.assertIsInstance(utcnow() >= naive, bool)

    def test_missing_git_raises_ar_error_not_raw_traceback(self) -> None:
        from unittest.mock import patch
        from autoresearch_lib import git_ops

        with patch.object(git_ops.subprocess, "run", side_effect=FileNotFoundError("git")):
            with self.assertRaises(autoresearch.ARError) as ctx:
                git_ops.find_repo(None)
            self.assertIn("git is unavailable", str(ctx.exception))

    def test_relay_template_substitution_is_single_pass(self) -> None:
        from autoresearch_lib import relay

        prompt_file = Path("my-{prompt}-repo/.autoresearch/relay/worker-001.prompt.md")
        rendered, use_stdin = relay._render_agent_cmd(
            "agent --file {prompt_file}", prompt_file, "SECRET_PROMPT_BODY"
        )
        self.assertFalse(use_stdin)
        self.assertIn("my-{prompt}-repo", rendered)
        self.assertNotIn("SECRET_PROMPT_BODY", rendered)
        with self.assertRaises(autoresearch.ARError):
            relay._render_agent_cmd("agent -p {prompt}", prompt_file, "line1\nline2", platform_name="nt")

    def test_render_html_escapes_direction_commit_and_status(self) -> None:
        from autoresearch_lib import report, state as state_mod

        st = state_mod.replay(
            [
                {
                    "type": "config",
                    "goal": "g",
                    "branch": "b",
                    "measure": "m",
                    "metric": {"name": "score", "direction": '<img src=x onerror=alert("dir")>'},
                },
                {"type": "baseline", "commit": "0000000", "metric": 10.0},
                {
                    "type": "trial",
                    "run": 1,
                    "status": '" onclick="x',
                    "metric": 9.0,
                    "best_before": 10.0,
                    "commit": "<svg>ab",
                    "description": "desc",
                },
            ]
        )
        rendered = report.render_html(st, "ideas")
        self.assertNotIn('<img src=x onerror=alert("dir")>', rendered)
        self.assertIn("&lt;img src=x onerror=alert(&quot;dir&quot;)&gt;", rendered)
        self.assertNotIn("<code><svg>ab</code>", rendered)
        self.assertIn("<code>&lt;svg&gt;ab</code>", rendered)
        self.assertNotIn('class="" onclick="x"', rendered)
        self.assertIn("&quot; onclick=&quot;x", rendered)


if __name__ == "__main__":
    unittest.main()
