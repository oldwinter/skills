from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
SCRIPT = SKILL / "scripts" / "check_canvas.py"
sys.path.insert(0, str(SKILL / "scripts"))

import check_canvas  # noqa: E402

BASE = {
    "nodes": [
        {"id": "a", "type": "text", "x": 0, "y": 0, "width": 320, "height": 180, "text": "Input"},
        {"id": "b", "type": "text", "x": 440, "y": 0, "width": 320, "height": 180, "text": "Output"},
    ],
    "edges": [{"id": "e", "fromNode": "a", "toNode": "b"}],
}


class CanvasCheckTests(unittest.TestCase):
    def test_validation_results_and_read_only_behavior(self) -> None:
        cases = [("valid", copy.deepcopy(BASE), True)]
        for name, key, value in (
            ("duplicate-id", "id", "a"),
            ("negative-size", "width", -1),
            ("bool-coordinate", "x", True),
            ("nonfinite-coordinate", "x", float("nan")),
            ("oversized-coordinate", "x", 10**400),
            ("invalid-type", "type", []),
            ("invalid-color", "color", "7"),
        ):
            data = copy.deepcopy(BASE)
            data["nodes"][1][key] = value
            cases.append((name, data, False))
        for name, key, value in (
            ("dangling-edge", "toNode", "missing"),
            ("invalid-side", "fromSide", []),
            ("invalid-end", "toEnd", "diamond"),
            ("edge-collides-with-node-id", "id", "a"),
        ):
            data = copy.deepcopy(BASE)
            data["edges"][0][key] = value
            cases.append((name, data, False))
        for name, fields, expected in (
            ("missing-link", {"text": "[[missing.canvas]]"}, False),
            ("empty-file-ref", {"type": "file", "file": ""}, False),
            ("outside-vault", {"type": "file", "file": "../outside.canvas"}, False),
            ("rooted-posix-path", {"type": "file", "file": "/etc/passwd"}, False),
            ("rooted-backslash-path", {"type": "file", "file": r"\Windows\win.ini"}, False),
            ("drive-relative-path", {"type": "file", "file": "C:note.md"}, False),
            ("nul-reference", {"type": "file", "file": "bad\0.canvas"}, False),
            ("embed-cycle", {"type": "file", "file": "check.canvas"}, False),
            ("wikilink-embed-cycle", {"text": "![[check.canvas]]"}, False),
            ("navigation-cycle", {"text": "[[check.canvas|Return]]"}, True),
            ("code-span-wikilink-ignored", {"text": "Use `[[not-a-file]]` in prose"}, True),
            ("fenced-wikilink-ignored", {"text": "```cpp\n[[nodiscard]] int f();\n```"}, True),
            ("indented-closing-fence-does-not-leak-wikilink", {"text": "```md\n    ```\n[[not-a-real-link]]\n```"}, True),
            ("inline-triple-backtick-does-not-hide-broken-link", {"text": "```code``` inline\n[[missing.canvas]]"}, False),
            ("bracket-in-wikilink-alias-caught", {"text": "[[missing.canvas|See [1] more]]"}, False),
            ("invalid-subpath", {"type": "file", "file": "check.canvas", "subpath": "no-hash"}, False),
            ("bare-hash-subpath", {"type": "file", "file": "check.canvas", "subpath": "#"}, False),
            ("group-node", {"type": "group", "color": "#2f6b55"}, True),
            ("link-node", {"type": "link", "url": "https://example.com"}, True),
            ("link-node-empty-url", {"type": "link", "url": "   "}, False),
            ("link-node-missing-url", {"type": "link"}, False),
        ):
            data = copy.deepcopy(BASE)
            data["nodes"][0].update(fields)
            cases.append((name, data, expected))
        for value in (float("nan"), float("inf"), float("-inf")):
            data = copy.deepcopy(BASE)
            data["metadata"] = {"nested": [value]}
            cases.append((f"nonstandard-json-{value}", data, False))

        for name, data, expected in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                canvas = root / "check.canvas"
                original = json.dumps(data).encode("utf-8")
                canvas.write_bytes(original)
                report = check_canvas.validate_canvases(root, [Path("check.canvas")])
                self.assertEqual(report["valid"], expected, report)
                self.assertEqual(canvas.read_bytes(), original)
                self.assertEqual(list(root.iterdir()), [canvas])

    def test_cli_entrypoint_and_bom_support(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            canvas = root / "bom.canvas"
            original = ("\ufeff" + json.dumps(BASE)).encode("utf-8")
            canvas.write_bytes(original)
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--vault", directory, "bom.canvas"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["valid"])
            self.assertEqual(canvas.read_bytes(), original)

    def test_nested_file_reference_dotted_md_and_multihop_cycle(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "maps").mkdir()
            (root / "notes").mkdir()
            (root / "notes" / "v1.2.md").write_text("# release\n", encoding="utf-8")

            parent = copy.deepcopy(BASE)
            parent["nodes"][0].update(type="file", file="maps/child.canvas")
            parent["nodes"][1]["text"] = "See [[ notes/v1.2#Details | Release ]] and | [[notes/v1.2.md\\|Table]] |"
            child = copy.deepcopy(BASE)
            child["nodes"][0]["text"] = "[[maps/parent.canvas|Return]]"
            (root / "maps" / "parent.canvas").write_text(json.dumps(parent), encoding="utf-8")
            (root / "maps" / "child.canvas").write_text(json.dumps(child), encoding="utf-8")

            report = check_canvas.validate_canvases(root, [Path("maps/parent.canvas")])
            self.assertTrue(report["valid"], report)
            self.assertEqual(report["canvases"], 2)
            self.assertEqual(report["references"], 4)

            # File nodes must include the exact .md extension (no implicit .md fallback)
            no_ext = copy.deepcopy(BASE)
            no_ext["nodes"][0].update(type="file", file="notes/v1.2")
            (root / "maps" / "no-ext.canvas").write_text(json.dumps(no_ext), encoding="utf-8")
            no_ext_report = check_canvas.validate_canvases(root, [Path("maps/no-ext.canvas")])
            self.assertFalse(no_ext_report["valid"], no_ext_report)

            # Multi-hop embedding cycle: parent embeds child, child embeds parent
            child["nodes"][0].update(type="file", file="maps/parent.canvas")
            (root / "maps" / "child.canvas").write_text(json.dumps(child), encoding="utf-8")
            cyclic = check_canvas.validate_canvases(root, [Path("maps/parent.canvas")])
            self.assertFalse(cyclic["valid"])
            self.assertTrue(
                any("maps/parent.canvas: cyclic Canvas embedding" in e for e in cyclic["errors"]),
                cyclic["errors"],
            )

    def test_extensionless_wikilink_symlink_outside_vault_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            outer = Path(directory)
            secret = outer / "secret.md"
            secret.write_text("# outside\n", encoding="utf-8")
            vault = outer / "vault"
            vault.mkdir()
            link = vault / "escape.md"
            try:
                link.symlink_to(secret)
            except OSError:
                self.skipTest("symlinks require privilege on this platform")
            data = copy.deepcopy(BASE)
            data["nodes"][0]["text"] = "See [[escape]]"
            (vault / "check.canvas").write_text(json.dumps(data), encoding="utf-8")
            report = check_canvas.validate_canvases(vault, [Path("check.canvas")])
            self.assertFalse(report["valid"], report)
            self.assertTrue(
                any("reference outside vault" in e for e in report["errors"]),
                report["errors"],
            )

    def test_shipped_example_canvases_validate(self) -> None:
        examples_dir = SKILL / "examples"
        canvases = sorted(p.relative_to(SKILL) for p in examples_dir.glob("*.canvas"))
        self.assertGreaterEqual(len(canvases), 4)
        report = check_canvas.validate_canvases(SKILL, canvases)
        self.assertTrue(report["valid"], report)


if __name__ == "__main__":
    unittest.main()
