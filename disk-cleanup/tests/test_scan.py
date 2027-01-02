import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import scan as scan_mod  # noqa: E402

SCANNER = SCRIPTS_DIR / "scan.py"
LINUX_SCAN_ENV = (
    sys.platform == "linux"
    and Path("/proc/self/mountinfo").is_file()
    and shutil.which("du") is not None
    and shutil.which("df") is not None
)


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="disk-skill-test-")
        self.base = Path(self.temporary.name)
        self.root = self.base / "source"
        self.root.mkdir()
        self.output = self.base / "audit"

    def tearDown(self):
        self.temporary.cleanup()

    def scan(self, extra=None, environment=None, mount_fixture=None, root=None, output=None):
        command = [sys.executable, str(SCANNER)]
        if mount_fixture is not None:
            runner = (
                "import pathlib,runpy,sys; from unittest.mock import patch; "
                "original=pathlib.Path.read_text; data=sys.argv.pop(1); script=sys.argv.pop(1); "
                "sys.argv[0]=script; "
                "replacement=lambda p,*a,**k: data if str(p)=='/proc/self/mountinfo' else original(p,*a,**k); "
                "manager=patch.object(pathlib.Path,'read_text',replacement); manager.start(); runpy.run_path(script,run_name='__main__')"
            )
            command = [sys.executable, "-c", runner, mount_fixture, str(SCANNER)]
        command += ["--root", str(root or self.root), "--output", str(output or self.output), *(extra or [])]
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
        )
        summary_path = (output or self.output) / "summary.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else None
        return result, summary

    def test_help_prints_usage(self):
        result = subprocess.run(
            [sys.executable, str(SCANNER), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--root", result.stdout)
        self.assertIn("--output", result.stdout)

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_root_file_is_rejected(self):
        not_a_dir = self.base / "file.txt"
        not_a_dir.write_text("hello", encoding="utf-8")
        result, summary = self.scan(root=not_a_dir)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--root must be a directory", result.stderr)
        self.assertIsNone(summary)
        self.assertFalse(self.output.exists())

    def test_compute_rows_sets_root_slash_parent_percent_to_none(self):
        root = Path("/")
        rows = scan_mod.compute_rows({str(root): 1000, str(root / "var"): 400}, root, 2000)
        by_path = {row["path"]: row for row in rows}
        self.assertIsNone(by_path[str(root)]["parent_percent"])
        self.assertEqual(by_path[str(root)]["scope_percent"], 100.0)
        self.assertEqual(by_path[str(root / "var")]["parent_percent"], 40.0)

    def test_escape_du_exclude_escapes_backslashes_and_glob_metacharacters(self):
        escaped = scan_mod.escape_du_exclude(r"/mnt/a\b[1]*?")
        self.assertIn("\\\\", escaped)
        self.assertIn("[[]", escaped)
        self.assertIn("[*]", escaped)
        self.assertIn("[?]", escaped)

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_depth_and_percentages(self):
        leaf = self.root / "large" / "second" / "third"
        leaf.mkdir(parents=True)
        (leaf / "payload").write_bytes(b"x" * 131072)
        result, summary = self.scan()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(summary["complete"])
        rows = {row["path"]: row for row in summary["rows"]}
        self.assertIn(str(leaf.parent), rows)
        self.assertNotIn(str(leaf), rows)
        self.assertEqual(rows[str(self.root)]["scope_percent"], 100)
        self.assertEqual(rows[str(leaf.parent)]["parent_percent"], 100 * rows[str(leaf.parent)]["allocated_bytes"] / rows[str(leaf.parent.parent)]["allocated_bytes"])

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_hidden_directory_and_direct_file(self):
        (self.root / ".hidden").mkdir()
        data = self.root / "direct.bin"
        data.write_bytes(b"a" * 1048576)
        result, summary = self.scan()
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {row["path"]: row for row in summary["rows"]}
        self.assertIn(str(self.root / ".hidden"), rows)
        self.assertGreaterEqual(summary["scope_allocated_bytes"], data.stat().st_blocks * 512 + rows[str(self.root / ".hidden")]["allocated_bytes"])

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_does_not_follow_external_symlink(self):
        external = self.base / "external"
        external.mkdir()
        (external / "private").write_bytes(b"x" * 1048576)
        (self.root / "link").symlink_to(external, target_is_directory=True)
        result, summary = self.scan()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(summary["scope_allocated_bytes"], 1048576)
        self.assertFalse(any("/link/" in row["path"] for row in summary["rows"]))
        self.assertTrue((external / "private").exists())

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_canonicalizes_requested_root(self):
        link = self.base / "input-link"
        link.symlink_to(self.root, target_is_directory=True)
        result, summary = self.scan(root=link)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(summary["root"], str(self.root))

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_nul_records_support_tabs_and_newlines(self):
        special = self.root / "space\tand\nnewline"
        special.mkdir()
        (special / "data").write_bytes(b"data")
        result, summary = self.scan()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(special), {row["path"] for row in summary["rows"]})
        self.assertEqual((special / "data").read_bytes(), b"data")

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_same_device_mount_and_glob_characters_are_excluded(self):
        mounted = self.root / "mount [a]*"
        mounted.mkdir()
        (mounted / "other-filesystem").write_bytes(b"x" * 1048576)
        neighbor = self.root / "mount a123"
        neighbor.mkdir()
        escaped = str(mounted).replace(" ", "\\040")
        mountinfo = f"1 0 8:1 / / rw - ext4 /dev/test rw\n2 1 8:1 /other {escaped} rw - ext4 /dev/test rw\n"
        result, summary = self.scan(mount_fixture=mountinfo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(mounted), summary["excluded_paths"])
        rows = {row["path"] for row in summary["rows"]}
        self.assertNotIn(str(mounted), rows)
        self.assertIn(str(neighbor), rows)
        self.assertLess(summary["scope_allocated_bytes"], 1048576)

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_hardlinks_are_not_counted_twice(self):
        first = self.root / "first"
        second = self.root / "second"
        first.mkdir()
        second.mkdir()
        payload = first / "data"
        payload.write_bytes(b"x" * 1048576)
        os.link(payload, second / "data")
        expected = sum(path.stat().st_blocks * 512 for path in [self.root, first, second, payload])
        result, summary = self.scan()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(summary["scope_allocated_bytes"], expected)

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_audit_output_is_excluded_from_source(self):
        output = self.root / "audit[*]"
        result, summary = self.scan(output=output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(output), summary["excluded_paths"])
        self.assertNotIn(str(output), {row["path"] for row in summary["rows"]})
        self.assertEqual(len(summary["rows"]), 1)

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_existing_audit_directory_is_not_overwritten(self):
        self.output.mkdir()
        sentinel = self.output / "sentinel"
        sentinel.write_text("keep", encoding="utf-8")
        result, summary = self.scan()
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(summary)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")
        self.assertEqual(list(self.output.iterdir()), [sentinel])

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_output_cannot_contain_source(self):
        result, summary = self.scan(output=self.base)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--output cannot contain the scanned root", result.stderr)
        self.assertIsNone(summary)
        self.assertTrue(self.root.exists())

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_partial_du_is_explicit_and_keeps_errors(self):
        binary = self.base / "bin"
        binary.mkdir()
        fake_du = binary / "du"
        fake_du.write_text("#!/bin/sh\nfor last do :; done\nprintf '4096\\t%s\\000' \"$last\"\nprintf 'permission denied\\n' >&2\nexit 1\n", encoding="utf-8")
        fake_du.chmod(0o700)
        environment = dict(os.environ, PATH=str(binary) + os.pathsep + os.environ["PATH"])
        result, summary = self.scan(environment=environment)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(summary["complete"])
        self.assertEqual(summary["du_returncode"], 1)
        self.assertIn("permission denied", (self.output / "du.stderr.txt").read_text(encoding="utf-8"))
        self.assertIn("INCOMPLETE", (self.output / "report.md").read_text(encoding="utf-8"))

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_missing_root_is_not_a_success(self):
        result, summary = self.scan(root=self.root / "missing")
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(summary)
        self.assertFalse(self.output.exists())

    def test_non_linux_platforms_fail_closed_without_creating_output(self):
        runner = "\n".join(
            [
                "import argparse, datetime, glob, json, os, pathlib, re, runpy, shutil, subprocess, sys",
                "platform = sys.argv.pop(1)",
                "script = sys.argv.pop(1)",
                "sys.argv[0] = script",
                "sys.platform = platform",
                "runpy.run_path(script, run_name='__main__')",
            ]
        )
        for platform in ("darwin", "win32"):
            with self.subTest(platform=platform):
                output = self.base / f"audit-{platform}"
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        runner,
                        platform,
                        str(SCANNER),
                        "--root",
                        str(self.root),
                        "--output",
                        str(output),
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("unsupported OS", result.stderr)
                self.assertIn(platform, result.stderr)
                self.assertIn("df/du/diskutil", result.stderr)
                self.assertIn("windows-storage-audit", result.stderr)
                self.assertIn("windows-junk-sweep", result.stderr)
                self.assertFalse(output.exists())

    def test_missing_mountinfo_fails_closed_without_creating_output(self):
        runner = "\n".join(
            [
                "import argparse, datetime, glob, json, os, pathlib, re, runpy, shutil, subprocess, sys",
                "from unittest.mock import patch",
                "script = sys.argv.pop(1)",
                "sys.argv[0] = script",
                "sys.platform = 'linux'",
                "original = pathlib.Path.read_text",
                "def fake_read(p, *a, **k):",
                "    if p.as_posix() == '/proc/self/mountinfo':",
                "        raise FileNotFoundError('/proc/self/mountinfo')",
                "    return original(p, *a, **k)",
                "with patch.object(shutil, 'which', return_value='/usr/bin/fake'), patch.object(pathlib.Path, 'read_text', fake_read):",
                "    runpy.run_path(script, run_name='__main__')",
            ]
        )
        output = self.base / "audit-missing-mountinfo"
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                runner,
                str(SCANNER),
                "--root",
                str(self.root),
                "--output",
                str(output),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("/proc/self/mountinfo", result.stderr)
        self.assertIn("df/du/diskutil", result.stderr)
        self.assertIn("windows-storage-audit", result.stderr)
        self.assertFalse(output.exists())

    @unittest.skipUnless(LINUX_SCAN_ENV, "requires Linux /proc/self/mountinfo and GNU du/df")
    def test_payload_and_source_permissions_remain(self):
        payload = self.root / "keep"
        payload.write_bytes(b"keep this data")
        payload.chmod(0o640)
        before = payload.stat()
        result, summary = self.scan()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(summary["complete"])
        self.assertEqual(payload.read_bytes(), b"keep this data")
        self.assertEqual(payload.stat().st_mode, before.st_mode)
        self.assertEqual(payload.stat().st_ino, before.st_ino)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o700)


if __name__ == "__main__":
    unittest.main(verbosity=2)
