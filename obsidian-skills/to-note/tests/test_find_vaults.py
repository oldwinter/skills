"""Unit tests for obsidian-skills/to-note/scripts/find_vaults.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
SCRIPT = SKILL / "scripts" / "find_vaults.py"
sys.path.insert(0, str(SKILL / "scripts"))

import find_vaults  # noqa: E402


def make_vault(path: Path) -> Path:
    (path / ".obsidian").mkdir(parents=True, exist_ok=True)
    return path.resolve()


class FindVaultsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()

    def test_env_vault_wins_alone_and_invalid_env_falls_through(self) -> None:
        v_env = make_vault(self.home / "notes")
        v_reg = make_vault(self.home / "other")
        reg = self.home / ".config" / "obsidian" / "obsidian.json"
        reg.parent.mkdir(parents=True)
        reg.write_text(json.dumps({"vaults": {"1": {"path": str(v_reg), "open": True}}}), encoding="utf-8")

        found = find_vaults.discover_vaults(home=self.home, env={"OBSIDIAN_VAULT_ROOT": str(v_env)})
        self.assertEqual(found, [("env", v_env)])

        # Non-vault or whitespace-only OBSIDIAN_VAULT_ROOT falls through to registries
        not_vault = self.home / "plain"
        not_vault.mkdir()
        found2 = find_vaults.discover_vaults(home=self.home, env={"OBSIDIAN_VAULT_ROOT": str(not_vault)})
        self.assertEqual(found2, [("open", v_reg)])
        found3 = find_vaults.discover_vaults(home=self.home, env={"OBSIDIAN_VAULT_ROOT": "   "})
        self.assertEqual(found3, [("open", v_reg)])

    def test_empty_xdg_and_appdata_do_not_probe_cwd(self) -> None:
        for val in ("", "   "):
            regs = find_vaults.registries(home=self.home, env={"XDG_CONFIG_HOME": val, "APPDATA": val})
            self.assertIn(self.home / ".config" / "obsidian" / "obsidian.json", regs)
            self.assertIn(self.home / "AppData" / "Roaming" / "obsidian" / "obsidian.json", regs)

    def test_top_level_symlinked_vault_is_discovered_by_fallback_search(self) -> None:
        with tempfile.TemporaryDirectory() as external_tmp:
            external_vault = make_vault(Path(external_tmp) / "real-vault")
            link = self.home / "vault-link"
            try:
                link.symlink_to(external_vault, target_is_directory=True)
            except OSError:
                self.skipTest("symlinks require privilege on this platform")
            found = find_vaults.discover_vaults(home=self.home, env={})
            self.assertEqual(found, [("found", external_vault)])

    def test_cross_registry_ordering_dedup_and_malformed_resilience(self) -> None:
        v_recent = make_vault(self.home / "recent-vault")
        v_open_flatpak = make_vault(self.home / "open-vault")
        v_missing = self.home / "deleted-vault"

        # ~/.config has a recent vault + corrupt entries (bad ts, non-string path, missing dir)
        xdg_reg = self.home / ".config" / "obsidian" / "obsidian.json"
        xdg_reg.parent.mkdir(parents=True)
        xdg_reg.write_text(
            json.dumps(
                {
                    "vaults": {
                        "a": {"path": str(v_recent), "ts": 200},
                        "b": {"path": str(v_missing), "open": True, "ts": 999},
                        "c": {"path": 12345, "ts": "not-a-number"},
                        "d": "not-a-dict",
                    }
                }
            ),
            encoding="utf-8",
        )

        # Flatpak registry has an open vault + duplicate of recent + BOM
        fp_reg = self.home / ".var" / "app" / "md.obsidian.Obsidian" / "config" / "obsidian" / "obsidian.json"
        fp_reg.parent.mkdir(parents=True)
        fp_reg.write_text(
            "\ufeff"
            + json.dumps(
                {
                    "vaults": {
                        "x": {"path": str(v_open_flatpak), "open": True, "ts": 100},
                        "dup": {"path": str(v_recent), "ts": 50},
                    }
                }
            ),
            encoding="utf-8",
        )

        # Snap registry has vaults: null (must not crash)
        snap_reg = self.home / "snap" / "obsidian" / "current" / ".config" / "obsidian" / "obsidian.json"
        snap_reg.parent.mkdir(parents=True)
        snap_reg.write_text(json.dumps({"vaults": None}), encoding="utf-8")

        found = find_vaults.discover_vaults(home=self.home, env={})
        self.assertEqual(found, [("open", v_open_flatpak), ("recent", v_recent)])

        # Non-finite and boolean timestamps coerce cleanly to 0.0 without breaking sort
        for weird_ts in ("NaN", "inf", "-inf", True, False, None, "abc"):
            self.assertEqual(find_vaults._coerce_ts(weird_ts), 0.0, weird_ts)

    def test_nul_bytes_in_env_and_registry_do_not_crash(self) -> None:
        v_ok = make_vault(self.home / "good-vault")
        xdg_reg = self.home / ".config" / "obsidian" / "obsidian.json"
        xdg_reg.parent.mkdir(parents=True)
        xdg_reg.write_text(
            json.dumps(
                {
                    "vaults": {
                        "bad": {"path": "bad\x00path", "open": True, "ts": 999},
                        "ok": {"path": str(v_ok), "ts": 100},
                    }
                }
            ),
            encoding="utf-8",
        )
        found = find_vaults.discover_vaults(home=self.home, env={"OBSIDIAN_VAULT_ROOT": "foo\x00bar"})
        self.assertEqual(found, [("recent", v_ok)])
        self.assertFalse(find_vaults._safe_is_vault(Path("a\x00b")))
        self.assertIsNone(find_vaults._safe_resolve(Path("a\x00b")))

    def test_fallback_search_respects_depth_skip_and_nested_stop(self) -> None:
        ok_depth = make_vault(self.home / "a" / "b" / "c" / "ok")  # depth 4
        make_vault(self.home / "a" / "b" / "c" / "d" / "too-deep")  # depth 5
        make_vault(self.home / "node_modules" / "ignored")
        make_vault(self.home / ".hidden" / "ignored")
        outer = make_vault(self.home / "outer")
        make_vault(outer / "nested-inside-vault")
        icloud = make_vault(
            self.home / "Library" / "Mobile Documents" / "iCloud~md~obsidian" / "Documents" / "云笔记"
        )

        found = find_vaults.discover_vaults(home=self.home, env={})
        paths = [p for _, p in found]
        self.assertIn(ok_depth, paths)
        self.assertIn(outer, paths)
        self.assertIn(icloud, paths)
        self.assertEqual(len(paths), 3)
        self.assertTrue(all(src == "found" for src, _ in found))

    def test_cli_exit_codes_and_utf8_output(self) -> None:
        vault = make_vault(self.home / "中文库")
        env = dict(os.environ, OBSIDIAN_VAULT_ROOT=str(vault), PYTHONUTF8="1")
        ok = subprocess.run(
            [sys.executable, str(SCRIPT)],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(ok.stdout.strip(), f"env\t{vault}")

        # No vault found -> exit 1 (capture stderr so test output stays clean)
        import contextlib
        import io

        empty_home = self.home / "empty-home"
        empty_home.mkdir()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(find_vaults.main([], home=empty_home, env={}), 1)
        self.assertIn("no folder with a .obsidian directory", err.getvalue())

        # --help exits 0 without scanning home
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as exc:
            find_vaults.main(["--help"], home=empty_home, env={})
        self.assertEqual(exc.exception.code, 0)
        self.assertIn("Obsidian vaults", out.getvalue())


if __name__ == "__main__":
    unittest.main()
