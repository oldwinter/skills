"""Unit tests for windows-junk-sweep/scripts/safe_delete.py."""

from __future__ import annotations

import json
import ntpath
import os
from pathlib import Path
import posixpath
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import safe_delete  # noqa: E402

SCRIPT = SCRIPTS_DIR / "safe_delete.py"


class SafeDeleteGuardTests(unittest.TestCase):
    def test_depth_counts_windows_and_posix_components(self):
        self.assertEqual(safe_delete.depth("C:\\"), 1)
        self.assertEqual(safe_delete.depth("C:\\temp\\.."), 1)
        self.assertEqual(safe_delete.depth("\\\\?\\C:\\"), 1)
        self.assertEqual(safe_delete.depth("C:\\throwaway"), 2)
        self.assertEqual(safe_delete.depth(ntpath.join("C:\\", "Users", "sample")), 3)
        self.assertEqual(safe_delete.depth("/"), 1)
        self.assertEqual(safe_delete.depth("/tmp"), 2)
        self.assertEqual(safe_delete.depth("/tmp/work"), 3)

    def test_refuses_drive_roots_and_critical_windows_roots(self):
        for raw in (
            "C:\\",
            "C:/",
            "\\\\?\\C:\\",
            "C:\\temp\\..",
            "D:\\",
            "\\\\server\\share",
            "//server/share",
            "/",
        ):
            reason = safe_delete.refuse_reason(raw)
            self.assertIsNotNone(reason, f"expected refusal for {raw!r}")
            self.assertTrue(reason.startswith("refused: drive root"), f"{raw!r} -> {reason!r}")

        for raw in (
            "C:\\Windows",
            "c:\\windows\\",
            "\\\\.\\C:\\Windows",
            "\\??\\C:\\Windows",
            "C:\\Program Files",
            "C:\\Program Files (x86)",
            "C:\\ProgramData",
            "C:\\Users",
        ):
            reason = safe_delete.refuse_reason(raw)
            self.assertEqual(reason, "refused: critical root", f"{raw!r} -> {reason!r}")

        self.assertEqual(safe_delete.refuse_reason("\\\\.\\PhysicalDrive0"), "refused: device path")

    def test_refuses_shallow_relative_empty_and_placeholder_paths(self):
        for raw in ("/tmp", "/var", "/etc", "/Users", "/home"):
            self.assertEqual(safe_delete.refuse_reason(raw), "refused: shallow path", raw)

        for raw in ("relative/dir", ".", "..", "C:relative"):
            self.assertEqual(safe_delete.refuse_reason(raw), "refused: relative path", raw)

        for raw in ("", "   ", None):
            self.assertEqual(safe_delete.refuse_reason(raw), "refused: empty path", repr(raw))

        placeholder = ntpath.join("C:\\", "Temp", "<version>", "cache")
        self.assertEqual(safe_delete.refuse_reason(placeholder), "refused: placeholder path")

    def test_refuses_user_profile_roots_but_allows_descendants(self):
        win_profile = ntpath.join("C:\\", "Users", "sample-profile")
        win_child = ntpath.join(win_profile, "AppData", "Local", "Temp", "junk")
        self.assertEqual(safe_delete.refuse_reason(win_profile), "refused: user profile root")
        self.assertEqual(safe_delete.refuse_reason(win_profile + "\\"), "refused: user profile root")
        self.assertIsNone(safe_delete.refuse_reason(win_child))

        for posix_profile in (
            posixpath.join("/", "home", "sample-profile"),
            posixpath.join("/", "Users", "sample-profile"),
        ):
            self.assertEqual(safe_delete.refuse_reason(posix_profile), "refused: user profile root")
            self.assertIsNone(safe_delete.refuse_reason(posixpath.join(posix_profile, ".cache", "junk")))

        self.assertEqual(safe_delete.refuse_reason(str(Path.home())), "refused: user profile root")


class SafeDeleteExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="windows-junk-sweep-test-")
        self.base = Path(self.tmp.name)

    def tearDown(self):
        # Restore write permissions on any remaining read-only fixtures before cleanup.
        for root, dirs, files in os.walk(self.base):
            for name in files + dirs:
                p = os.path.join(root, name)
                if not os.path.islink(p):
                    try:
                        os.chmod(p, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
                    except OSError:
                        pass
        self.tmp.cleanup()

    def run_cli(self, manifest_items: list[dict], env: dict[str, str] | None = None):
        manifest_path = self.base / "manifest.json"
        receipt_path = self.base / "receipt.json"
        manifest_path.write_text(json.dumps(manifest_items, indent=2), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(SCRIPT), str(manifest_path), str(receipt_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        receipt = json.loads(receipt_path.read_text(encoding="utf-8")) if receipt_path.exists() else None
        return result, receipt

    def make_dir_link(self, link_path: Path, target_dir: Path) -> bool:
        """Create a directory symlink (or NTFS junction on Windows); return False if unavailable."""
        if os.name == "nt":
            res = subprocess.run(
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(link_path), str(target_dir)],
                capture_output=True,
            )
            if res.returncode == 0:
                return True
        try:
            os.symlink(target_dir, link_path, target_is_directory=True)
            return True
        except OSError:
            return False

    def test_help_prints_usage(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("manifest", result.stdout)
        self.assertIn("receipt", result.stdout)

    def test_manifest_processing_removes_nested_dir_readonly_and_single_file_and_tracks_missing(self):
        nested = self.base / "cache-dir"
        (nested / "a" / "b").mkdir(parents=True)
        (nested / "a" / "normal.bin").write_bytes(b"a" * 2048)
        readonly = nested / "a" / "b" / "readonly.bin"
        readonly.write_bytes(b"b" * 1024)
        os.chmod(readonly, stat.S_IREAD)

        single = self.base / "spent-installer.msi"
        single.write_bytes(b"c" * 4096)

        missing = self.base / "already-gone"

        result, receipt = self.run_cli(
            [
                {"path": str(nested), "note": "nested cache with readonly file"},
                {"path": str(single), "note": "single installer"},
                {"path": str(missing), "note": "absent path"},
                {"path": "C:\\", "note": "drive root should be refused"},
            ]
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        stdout_summary = json.loads(result.stdout)
        self.assertEqual(stdout_summary["targets"], 4)
        self.assertEqual(stdout_summary["locked_files"], 0)

        self.assertIsNotNone(receipt)
        self.assertEqual(receipt["targets"], 4)
        self.assertEqual(len(receipt["rows"]), 4)

        row_nested, row_single, row_missing, row_root = receipt["rows"]
        self.assertEqual(row_nested["outcome"], "removed")
        self.assertEqual(row_nested["bytes"], 3072)
        self.assertEqual(row_nested["removed_bytes"], 3072)
        self.assertEqual(row_nested["files"], 2)
        self.assertFalse(nested.exists())

        self.assertEqual(row_single["outcome"], "removed")
        self.assertEqual(row_single["bytes"], 4096)
        self.assertEqual(row_single["removed_bytes"], 4096)
        self.assertEqual(row_single["files"], 1)
        self.assertFalse(single.exists())

        self.assertEqual(row_missing["outcome"], "missing")
        self.assertEqual(row_root["outcome"], "refused: drive root")

    def test_refuses_configured_user_profile_root_without_touching_contents(self):
        fake_profile = self.base / "profile-root"
        fake_profile.mkdir()
        sentinel = fake_profile / "important.txt"
        sentinel.write_text("keep me", encoding="utf-8")

        env = dict(os.environ, USERPROFILE=str(fake_profile))
        if os.name != "nt":
            env["HOME"] = str(fake_profile)

        result, receipt = self.run_cli(
            [{"path": str(fake_profile), "note": "must be refused"}],
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(receipt["rows"][0]["outcome"], "refused: user profile root")
        self.assertTrue(sentinel.exists())
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep me")

    def test_symlink_and_junction_targets_are_never_traversed_or_deleted(self):
        outside = self.base / "protected-outside"
        outside.mkdir()
        sentinel = outside / "keep.bin"
        sentinel.write_bytes(b"keep" * 1024)

        target_dir = self.base / "sweep-me"
        target_dir.mkdir()
        (target_dir / "disposable.tmp").write_bytes(b"x" * 512)
        nested_link = target_dir / "link-to-outside"
        top_link = self.base / "top-level-link"

        if not self.make_dir_link(nested_link, outside) or not self.make_dir_link(top_link, outside):
            self.skipTest("Symlink/junction creation unavailable in this environment")

        # Measuring a symlink/junction must not count its target's bytes.
        self.assertEqual(safe_delete.size(str(top_link)), (0, 0))
        self.assertEqual(safe_delete.size(str(target_dir)), (512, 1))

        manifest_items = [
            {"path": str(target_dir), "note": "dir containing junction/symlink"},
            {"path": str(top_link), "note": "top-level junction/symlink"},
        ]

        dangling_link = self.base / "dangling-link"
        dangling_added = False
        if os.name != "nt":
            os.symlink(self.base / "does-not-exist", dangling_link)
            manifest_items.append({"path": str(dangling_link), "note": "dangling symlink"})
            dangling_added = True

        result, receipt = self.run_cli(manifest_items)
        self.assertEqual(result.returncode, 0, result.stderr)

        self.assertEqual(receipt["rows"][0]["outcome"], "removed")
        self.assertEqual(receipt["rows"][0]["bytes"], 512)
        self.assertEqual(receipt["rows"][0]["junctions"], 1)
        self.assertFalse(os.path.lexists(str(target_dir)))

        self.assertEqual(receipt["rows"][1]["outcome"], "removed")
        self.assertEqual(receipt["rows"][1]["bytes"], 0)
        self.assertEqual(receipt["rows"][1]["junctions"], 1)
        self.assertFalse(os.path.lexists(str(top_link)))

        if dangling_added:
            self.assertEqual(receipt["rows"][2]["outcome"], "removed")
            self.assertFalse(os.path.lexists(str(dangling_link)))

        # Protected target outside the manifest must remain completely intact.
        self.assertTrue(sentinel.exists())
        self.assertEqual(sentinel.read_bytes(), b"keep" * 1024)

    def test_locked_file_reports_partial_and_counts_locked(self):
        target = self.base / "partial-dir"
        target.mkdir()
        removable = target / "ok.tmp"
        removable.write_bytes(b"a" * 1000)
        locked = target / "in-use.lock"
        locked.write_bytes(b"b" * 2000)

        receipt_path = self.base / "receipt.json"
        original_unlink = os.unlink

        def deny_locked(path):
            if os.path.basename(str(path)) == "in-use.lock":
                raise PermissionError(13, "file in use")
            return original_unlink(path)

        with mock.patch.object(safe_delete.os, "unlink", side_effect=deny_locked):
            receipt = safe_delete.process_manifest(
                [{"path": str(target), "note": "contains locked file"}],
                str(receipt_path),
            )

        row = receipt["rows"][0]
        self.assertEqual(row["outcome"], "partial")
        self.assertEqual(row["bytes"], 3000)
        self.assertEqual(row["removed_bytes"], 1000)
        self.assertEqual(row["files"], 1)
        self.assertEqual(row["locked"], 1)
        self.assertEqual(receipt["locked_files"], 1)
        self.assertFalse(removable.exists())
        self.assertTrue(locked.exists())

    def test_surviving_empty_directory_reports_partial_not_removed(self):
        target = self.base / "deny-acl-skeleton"
        target.mkdir()
        (target / "gone.tmp").write_bytes(b"z" * 512)
        receipt_path = self.base / "receipt.json"

        with mock.patch.object(safe_delete.os, "rmdir", side_effect=PermissionError(5, "deny acl")):
            receipt = safe_delete.process_manifest(
                [{"path": str(target), "note": "surviving skeleton"}],
                str(receipt_path),
            )

        row = receipt["rows"][0]
        self.assertEqual(row["outcome"], "partial")
        self.assertEqual(row["removed_bytes"], 512)
        self.assertGreaterEqual(row["locked"], 1)
        self.assertTrue(target.exists())

    def test_refuses_target_behind_ancestor_symlink_or_junction(self):
        protected = self.base / "protected-real"
        (protected / "sub").mkdir(parents=True)
        sentinel = protected / "sub" / "secret.bin"
        sentinel.write_bytes(b"keep-me")

        link_dir = self.base / "ancestor-link"
        if not self.make_dir_link(link_dir, protected):
            self.skipTest("Symlink/junction creation unavailable")

        def _cleanup_link() -> None:
            if not os.path.lexists(str(link_dir)):
                return
            try:
                safe_delete._unlink_reparse(str(link_dir))
            except OSError:
                pass

        self.addCleanup(_cleanup_link)

        via_link = link_dir / "sub"
        result, receipt = self.run_cli([{"path": str(via_link), "note": "must be refused"}])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(receipt["rows"][0]["outcome"], "refused: ancestor is symlink or reparse point")
        self.assertTrue(sentinel.exists())

    def test_validates_receipt_path_before_deleting_and_refuses_overwrite_without_force(self):
        target = self.base / "do-not-delete-yet"
        target.mkdir()
        (target / "keep.txt").write_text("safe", encoding="utf-8")

        missing_parent_receipt = self.base / "no-such-dir" / "receipt.json"
        with self.assertRaises(FileNotFoundError):
            safe_delete.process_manifest([{"path": str(target), "note": "x"}], str(missing_parent_receipt))
        self.assertTrue((target / "keep.txt").exists())

        existing_receipt = self.base / "existing-receipt.json"
        existing_receipt.write_text('{"old": true}\n', encoding="utf-8")
        with self.assertRaises(FileExistsError):
            safe_delete.process_manifest([{"path": str(target), "note": "x"}], str(existing_receipt))
        self.assertTrue((target / "keep.txt").exists())
        self.assertEqual(existing_receipt.read_text(encoding="utf-8"), '{"old": true}\n')

        receipt = safe_delete.process_manifest(
            [{"path": str(target), "note": "x"}], str(existing_receipt), overwrite=True
        )
        self.assertEqual(receipt["rows"][0]["outcome"], "removed")
        self.assertFalse(target.exists())

    def test_removes_readonly_directory_tree_and_handles_wof_reparse_stat(self):
        ro_dir = self.base / "ro-dir"
        (ro_dir / "sub").mkdir(parents=True)
        (ro_dir / "sub" / "f.tmp").write_bytes(b"abc")
        os.chmod(ro_dir / "sub", stat.S_IREAD | stat.S_IEXEC)
        os.chmod(ro_dir, stat.S_IREAD | stat.S_IEXEC)

        result, receipt = self.run_cli([{"path": str(ro_dir), "note": "readonly dir"}])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(receipt["rows"][0]["outcome"], "removed")
        self.assertFalse(ro_dir.exists())

        # Non-surrogate WOF reparse tag (0x80000017) is not treated as a symlink/junction
        fake_wof = mock.Mock(st_mode=stat.S_IFREG | 0o644, st_file_attributes=safe_delete.REPARSE, st_reparse_tag=0x80000017)
        fake_junction = mock.Mock(st_mode=stat.S_IFDIR | 0o755, st_file_attributes=safe_delete.REPARSE, st_reparse_tag=0xA0000003)
        self.assertFalse(safe_delete._is_reparse_stat(fake_wof))
        self.assertTrue(safe_delete._is_reparse_stat(fake_junction))


if __name__ == "__main__":
    unittest.main(verbosity=2)
