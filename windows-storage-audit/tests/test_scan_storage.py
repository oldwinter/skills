"""Unit and Windows filesystem fixture tests for scan_storage.py."""

import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import scan_storage  # noqa: E402

SCANNER = SCRIPTS_DIR / "scan_storage.py"


class CrossPlatformScanTests(unittest.TestCase):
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
        self.assertIn("--large-mib", result.stdout)

    def test_io_path_prefixes_once(self):
        self.assertEqual(scan_storage.io_path("C:\\Temp\\scan"), "\\\\?\\C:\\Temp\\scan")
        self.assertEqual(scan_storage.io_path("\\\\?\\C:\\Temp\\scan"), "\\\\?\\C:\\Temp\\scan")

    def test_inside_detects_descendants_and_rejects_siblings(self):
        with tempfile.TemporaryDirectory(prefix="windows-storage-audit-inside-") as tmp:
            base = Path(tmp)
            parent = base / "root"
            child = parent / "sub" / "leaf"
            sibling = base / "root2"
            self.assertTrue(scan_storage.inside(str(parent), str(parent)))
            self.assertTrue(scan_storage.inside(str(child), str(parent)))
            self.assertFalse(scan_storage.inside(str(sibling), str(parent)))
            self.assertFalse(scan_storage.inside(str(base), str(parent)))

    def test_disk_snapshot_returns_valid_usage_and_records_errors(self):
        with tempfile.TemporaryDirectory(prefix="windows-storage-audit-snap-") as tmp:
            records = scan_storage.disk_snapshot([tmp])
            self.assertEqual(len(records), 1)
            self.assertIn("total", records[0])
            self.assertIn("free", records[0])
            self.assertGreater(records[0]["total"], 0)

            with mock.patch.object(scan_storage.shutil, "disk_usage", side_effect=OSError("unavailable")):
                errored = scan_storage.disk_snapshot([tmp])
            self.assertEqual(len(errored), 1)
            self.assertIn("error", errored[0])

    @unittest.skipIf(os.name == "nt", "non-Windows CLI guard test")
    def test_non_windows_invocation_fails_without_creating_output(self):
        with tempfile.TemporaryDirectory(prefix="windows-storage-audit-nonwin-") as tmp:
            base = Path(tmp)
            root = base / "source"
            root.mkdir()
            output = base / "report"
            result = subprocess.run(
                [sys.executable, str(SCANNER), "--root", str(root), "--output", str(output)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("This scanner requires Windows", result.stderr)
            self.assertFalse(output.exists())

    def test_reparse_classification_distinguishes_wof_from_name_surrogates(self):
        wof = mock.Mock(st_file_attributes=scan_storage.REPARSE, st_reparse_tag=scan_storage.IO_REPARSE_TAG_WOF)
        symlink = mock.Mock(st_file_attributes=scan_storage.REPARSE, st_reparse_tag=0xA000000C)
        junction = mock.Mock(st_file_attributes=scan_storage.REPARSE, st_reparse_tag=0xA0000003)
        untagged = mock.Mock(st_file_attributes=scan_storage.REPARSE, st_reparse_tag=0)
        plain = mock.Mock(st_file_attributes=0, st_reparse_tag=0)
        self.assertFalse(scan_storage.is_redirected_reparse(wof))
        self.assertTrue(scan_storage.is_redirected_reparse(symlink))
        self.assertTrue(scan_storage.is_redirected_reparse(junction))
        self.assertTrue(scan_storage.is_redirected_reparse(untagged))
        self.assertFalse(scan_storage.is_redirected_reparse(plain))

    def test_format_mtime_handles_normal_and_out_of_range_timestamps(self):
        iso = scan_storage.format_mtime(1700000000.0)
        self.assertIn("2023-11-", iso)
        # Out-of-range NTFS year-30000 timestamp must not raise OverflowError/ValueError
        fallback = scan_storage.format_mtime(1e15)
        self.assertTrue(fallback.startswith("epoch:"))

    def test_collect_system_storage_ps1_writes_bom_free_utf8_and_guards_null_parent(self):
        ps1 = (SCRIPTS_DIR / "collect_system_storage.ps1").read_text(encoding="utf-8")
        self.assertIn("UTF8Encoding]::new($false)", ps1)
        self.assertNotIn("Set-Content", ps1)
        self.assertIn("[IO.Directory]::CreateDirectory", ps1)
        self.assertIn("if ($null -ne $parentPath)", ps1)


@unittest.skipUnless(os.name == "nt", "Windows filesystem tests")
class ScanTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="windows-storage-audit-test-"))
        self.root = self.base / "source"
        self.root.mkdir()
        self._junctions: list[Path] = []

    def tearDown(self):
        for junction in reversed(self._junctions):
            try:
                os.rmdir(scan_storage.io_path(str(junction)))
            except OSError:
                pass
        shutil.rmtree(scan_storage.io_path(str(self.base)), ignore_errors=True)

    def invoke(self, *extra, output=None, roots=None):
        target = output or self.base / "report"
        command = [sys.executable, str(SCANNER), "--output", str(target), "--large-mib", "0"]
        for root in roots or [self.root]:
            command.extend(["--root", str(root)])
        result = subprocess.run(command + list(extra), capture_output=True, text=True, encoding="utf-8", errors="replace")
        return result, target

    def summary(self, output):
        return json.loads((output / "summary.json").read_text(encoding="utf-8"))

    def test_hardlinks_count_once_and_output_is_excluded(self):
        data = self.root / "data.bin"
        data.write_bytes(b"x" * 8192)
        os.link(data, self.root / "alias.bin")
        result, output = self.invoke(output=self.root / "report")
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = self.summary(output)
        totals = summary["roots"][str(self.root)]
        self.assertEqual(totals["files"], 2)
        self.assertEqual(totals["logical"], 16384)
        self.assertEqual(totals["allocated_entries"], 2 * totals["allocated_unique"])
        self.assertEqual(summary["counts"]["duplicate_hardlinks"], 1)
        self.assertEqual(data.read_bytes(), b"x" * 8192)

    def test_existing_report_is_not_overwritten(self):
        output = self.base / "report"
        output.mkdir()
        marker = output / "summary.json"
        marker.write_text("keep me", encoding="utf-8")
        result, _ = self.invoke(output=output)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep me")
        self.assertEqual(list(output.iterdir()), [marker])

    def test_overlapping_roots_are_rejected_before_output(self):
        child = self.root / "child"
        child.mkdir()
        result, output = self.invoke(roots=[self.root, child])
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())

    def make_junction(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "keep.bin").write_bytes(b"outside data")
        junction = self.root / "redirect"
        result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(outside)], capture_output=True)
        if result.returncode:
            self.skipTest("Junction creation not available")
        self._junctions.append(junction)
        return junction, outside

    def test_junction_target_is_not_traversed(self):
        _, outside = self.make_junction()
        result, output = self.invoke()
        self.assertEqual(result.returncode, 2, result.stderr)
        summary = self.summary(output)
        self.assertTrue(summary["partial"])
        self.assertEqual(summary["counts"]["files"], 0)
        self.assertEqual(summary["counts"]["skipped_entries"], 1)
        self.assertEqual((outside / "keep.bin").read_bytes(), b"outside data")

    def test_redirected_root_and_output_ancestor_are_rejected(self):
        junction, _ = self.make_junction()
        result, output = self.invoke(roots=[junction])
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())
        result, output = self.invoke(output=junction / "report")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())

    def test_sparse_file_does_not_count_its_logical_length_as_allocation(self):
        data = self.root / "sparse.bin"
        data.touch()
        flag = subprocess.run(["fsutil.exe", "sparse", "setflag", str(data)], capture_output=True)
        if flag.returncode:
            self.skipTest("Sparse files unavailable on this volume")
        # Avoid stream.truncate(): on Windows CPython calls UCRT _chsize_s(), which
        # writes zero blocks and can allocate sparse NTFS chunks unpredictably.
        import ctypes
        from ctypes import wintypes
        import msvcrt

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.SetFilePointerEx.argtypes = [wintypes.HANDLE, ctypes.c_longlong, ctypes.c_void_p, wintypes.DWORD]
        kernel.SetFilePointerEx.restype = wintypes.BOOL
        kernel.SetEndOfFile.argtypes = [wintypes.HANDLE]
        kernel.SetEndOfFile.restype = wintypes.BOOL
        with data.open("r+b") as stream:
            handle = wintypes.HANDLE(msvcrt.get_osfhandle(stream.fileno()))
            if not kernel.SetFilePointerEx(handle, 64 * 1024 * 1024, None, 0):
                raise ctypes.WinError(ctypes.get_last_error())
            if not kernel.SetEndOfFile(handle):
                raise ctypes.WinError(ctypes.get_last_error())
        result, output = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        totals = self.summary(output)["roots"][str(self.root)]
        self.assertEqual(totals["logical"], 64 * 1024 * 1024)
        self.assertLess(totals["allocated_unique"], 1024 * 1024)
        self.assertEqual(totals["estimated_bytes"], 0)

    def test_compressed_allocation_and_unicode_paths(self):
        data = self.root / "資料 [one].bin"
        data.write_bytes(b"compressible\n" * 100000)
        flag = subprocess.run(["compact.exe", "/C", str(data)], capture_output=True)
        if flag.returncode:
            self.skipTest("NTFS compression unavailable on this volume")
        result, output = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        totals = self.summary(output)["roots"][str(self.root)]
        self.assertLess(totals["allocated_unique"], totals["logical"] / 2)
        with (output / "large-files.csv").open(encoding="utf-8-sig", newline="") as stream:
            self.assertEqual(next(csv.DictReader(stream))["path"], str(data))

    def test_allocation_failure_keeps_explicit_estimate_and_partial_exit(self):
        (self.root / "data.bin").write_bytes(b"a" * 8192)
        output = self.base / "report"
        argv = [str(SCANNER), "--root", str(self.root), "--output", str(output)]
        with mock.patch.object(scan_storage.WindowsAllocation, "read", side_effect=PermissionError(5, "fixture denied")), mock.patch.object(sys, "argv", argv):
            self.assertEqual(scan_storage.main(), 2)
        totals = self.summary(output)["roots"][str(self.root)]
        self.assertEqual(totals["logical"], 8192)
        self.assertEqual(totals["estimated_bytes"], 8192)
        self.assertIn("allocation-estimated-from-logical", (output / "errors.csv").read_text(encoding="utf-8-sig"))

    def test_unreadable_directory_preserves_readable_totals(self):
        (self.root / "visible.bin").write_bytes(b"a" * 8192)
        blocked = self.root / "blocked"
        blocked.mkdir()
        (blocked / "unreadable.bin").write_bytes(b"b" * 4096)
        output = self.base / "report"
        argv = [str(SCANNER), "--root", str(self.root), "--output", str(output)]
        original = os.scandir

        def enumerate_with_denial(path):
            if os.fspath(path) == scan_storage.io_path(str(blocked)):
                raise PermissionError(5, "fixture denied")
            return original(path)

        with mock.patch.object(scan_storage.os, "scandir", side_effect=enumerate_with_denial), mock.patch.object(sys, "argv", argv):
            self.assertEqual(scan_storage.main(), 2)
        summary = self.summary(output)
        self.assertEqual(summary["roots"][str(self.root)]["logical"], 8192)
        self.assertEqual(summary["counts"]["errors"], 1)
        self.assertIn(str(blocked), (output / "errors.csv").read_text(encoding="utf-8-sig"))

    def test_deep_long_path_is_enumerated(self):
        deep = self.root
        for number in range(12):
            deep = deep / ("directory-with-long-name-" + str(number))
        os.makedirs(scan_storage.io_path(str(deep)))
        with open(scan_storage.io_path(str(deep / "data.bin")), "wb") as stream:
            stream.write(b"data")
        result, output = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.summary(output)["counts"]["files"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
