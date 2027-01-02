"""Stdlib-only unit tests for deck-style-gallery/scripts/*."""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

SKILL = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))

import build_pptx  # noqa: E402
import contact_sheet  # noqa: E402
import vendor_fonts  # noqa: E402


SAMPLE_CSS = """\
/* cyrillic */
@font-face {
  font-family: 'Inter';
  font-display: swap;
  src: url(https://fonts.gstatic.com/s/inter/cyr.woff2) format('woff2');
}
/* latin */
@font-face {
  font-family: 'Inter';
  font-display: swap;
  src: url('https://fonts.gstatic.com/s/inter/latin.woff2') format('woff2');
}
/* latin-ext */
@font-face {
  font-family: 'Inter';
  font-display: swap;
  src: url(https://fonts.gstatic.com/s/inter/latin-ext.woff2) format('woff2');
}
"""


class VendorFontsTests(unittest.TestCase):
    def test_cjk_classification_keeps_latin_small_caps_as_latin(self) -> None:
        for cjk in ("Noto Sans SC:wght@400;700", "Noto Serif TC", "Noto Sans JP", "Source Han Sans SC", "IBM Plex Sans KR"):
            self.assertTrue(vendor_fonts.is_cjk_family(cjk), cjk)
        for latin in (
            "Cormorant SC:wght@600",
            "Alegreya SC",
            "Spectral SC",
            "Inter:wght@400..900",
            "Newsreader",
            "Noto Sans",
            "Noto Serif",
            "Noto Sans Mono",
            "Noto Sans Display",
        ):
            self.assertFalse(vendor_fonts.is_cjk_family(latin), latin)

    def test_vendor_splits_latin_and_cjk_writes_subdir_fonts_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            slide_dir = Path(tmpdir) / "deck"
            slide_dir.mkdir()
            html = slide_dir / "slide-1.html"
            html.write_text(
                "<!doctype html><head>\n"
                '<link rel="preload" href="https://fonts.googleapis.com/css2?family=Ignored" as="style">\n'
                "<link rel='stylesheet' href='https://fonts.googleapis.com/css2?family=Inter:wght@400;700&amp;family=Cormorant+SC:wght@600&amp;family=Noto+Sans+SC:wght@400;700&amp;display=swap'>\n"
                "</head><body>你好世界</body>\n",
                encoding="utf-8",
            )

            calls: list[str] = []

            def fake_fetch(url: str) -> bytes:
                calls.append(url)
                if "css2" in url:
                    return SAMPLE_CSS.encode("utf-8")
                return b"WOFF2-BYTES"

            with patch.object(vendor_fonts, "fetch", side_effect=fake_fetch):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    code = vendor_fonts.main([str(html)])
                self.assertEqual(code, 0)
                self.assertIn("vendored", buf.getvalue())

                # Second run is idempotent and makes zero extra downloads
                before = len(calls)
                self.assertFalse(vendor_fonts.vendor_html_file(html))
                self.assertEqual(len(calls), before)

            updated = html.read_text(encoding="utf-8")
            self.assertIn("你好世界", updated)
            self.assertIn('rel="preload"', updated)
            self.assertIn('href="fonts/g-', updated)
            self.assertIn("family=Noto+Sans+SC", updated)
            self.assertNotIn("family=Inter", updated)
            self.assertNotIn("family=Cormorant+SC", updated)

            css_files = list((slide_dir / "fonts").glob("g-*.css"))
            woff_files = list((slide_dir / "fonts").glob("g-*.woff2"))
            self.assertEqual(len(css_files), 1)
            self.assertEqual(len(woff_files), 2)
            css_text = css_files[0].read_text(encoding="utf-8")
            self.assertIn("font-display: block", css_text)
            self.assertNotIn("cyr.woff2", css_text)

    def test_empty_args_returns_usage_code_2_and_cjk_only_is_not_rewritten(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            self.assertEqual(vendor_fonts.main([]), 2)

        # Missing file and directory inputs return exit 2 cleanly instead of traceback
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(vendor_fonts.main([str(root / "missing.html")]), 2)
                self.assertEqual(vendor_fonts.main([str(root)]), 2)
            self.assertIn("file not found", err.getvalue())

            # CJK-only link with single quotes should NOT be rewritten or reported as vendored
            html = root / "cjk.html"
            original = "<link rel='stylesheet' href='https://fonts.googleapis.com/css2?family=Noto+Sans+SC:wght@400&display=swap'>\n"
            html.write_text(original, encoding="utf-8")
            self.assertFalse(vendor_fonts.vendor_html_file(html))
            self.assertEqual(html.read_text(encoding="utf-8"), original)

    def test_cjk_regex_in_sync_between_vendor_fonts_and_render_cjs(self) -> None:
        render_src = (SCRIPTS / "render.cjs").read_text(encoding="utf-8")
        self.assertIn(f"const CJK_RE = /{vendor_fonts.CJK.pattern}/i;", render_src)

    def test_vendor_supports_google_fonts_css_v1_pipe_syntax(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            slide_dir = Path(tmpdir) / "deck"
            slide_dir.mkdir()
            html = slide_dir / "v1.html"
            html.write_text(
                '<link rel="stylesheet" href="https://fonts.googleapis.com/css?family=Inter:400,700|Noto+Sans+SC:400">\n',
                encoding="utf-8",
            )

            def fake_fetch(url: str) -> bytes:
                return SAMPLE_CSS.encode("utf-8") if "css2" in url else b"WOFF2"

            with patch.object(vendor_fonts, "fetch", side_effect=fake_fetch):
                self.assertTrue(vendor_fonts.vendor_html_file(html))
            updated = html.read_text(encoding="utf-8")
            self.assertIn('href="fonts/g-', updated)
            self.assertIn("family=Noto+Sans+SC", updated)
            self.assertNotIn("family=Inter", updated)


class ContactSheetAndPptxTests(unittest.TestCase):
    def test_contact_sheet_layout_and_stubbed_pil(self) -> None:
        self.assertEqual(contact_sheet.sheet_size(1), (3220, 900))
        self.assertEqual(contact_sheet.sheet_size(4), (3220, 1820))
        self.assertEqual(contact_sheet.tile_origin(3), (1620, 920))
        with self.assertRaises(ValueError):
            contact_sheet.sheet_size(0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(contact_sheet.main(["sheet.png"]), 2)

        events: list[tuple] = []

        class FakeImageObj:
            def __init__(self, label: str) -> None:
                self.label = label
                self.closed = False

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.closed = True
                events.append(("close", self.label))

            def convert(self, mode: str):
                return self

            def resize(self, size, resample):
                events.append(("resize", self.label, size))
                return self

            def paste(self, tile, pos):
                events.append(("paste", tile.label, pos))

            def save(self, out: str):
                events.append(("save", out))

        fake_pil_image = types.SimpleNamespace(
            Resampling=types.SimpleNamespace(LANCZOS="LANCZOS"),
            new=lambda mode, size, bg: FakeImageObj(f"sheet:{size}"),
            open=lambda p: FakeImageObj(p),
        )
        fake_pil = types.SimpleNamespace(Image=fake_pil_image)
        with patch.dict(sys.modules, {"PIL": fake_pil, "PIL.Image": fake_pil_image}):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = contact_sheet.main(["out.png", "a.png", "b.png"])
        self.assertEqual(code, 0)
        self.assertIn(("close", "a.png"), events)
        self.assertIn(("close", "b.png"), events)
        self.assertIn(("save", "out.png"), events)

    def test_build_pptx_usage_and_exact_16_9_stubbed(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(build_pptx.main(["deck.pptx"]), 2)

        added: list[tuple] = []

        class FakeShapes:
            def add_picture(self, png, left, top, w, h):
                added.append((png, left, top, w, h))

        class FakeSlides:
            def add_slide(self, layout):
                return types.SimpleNamespace(shapes=FakeShapes())

        class FakePresentation:
            def __init__(self) -> None:
                self.slide_width = 0
                self.slide_height = 0
                self.slide_layouts = [None] * 7
                self.slides = FakeSlides()
                self.saved = None

            def save(self, path: str) -> None:
                self.saved = path
                added.append(("save", path))

        fake_pptx = types.SimpleNamespace(Presentation=FakePresentation)
        fake_util = types.SimpleNamespace(Inches=lambda v: round(v * 914400))
        with patch.dict(sys.modules, {"pptx": fake_pptx, "pptx.util": fake_util}):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = build_pptx.main(["deck.pptx", "s1.png", "s2.png"])
        self.assertEqual(code, 0)
        self.assertEqual(added[0][3], 12192000)  # exact 16:9 width EMU
        self.assertEqual(added[0][4], 6858000)   # exact 16:9 height EMU
        self.assertIn(("save", "deck.pptx"), added)

        # Missing optional runtime dependencies exit 2 cleanly instead of traceback
        with patch.dict(sys.modules, {"PIL": None, "PIL.Image": None}):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(contact_sheet.main(["out.png", "a.png"]), 2)
            self.assertIn("Pillow", err.getvalue())
        with patch.dict(sys.modules, {"pptx": None, "pptx.util": None}):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(build_pptx.main(["deck.pptx", "s1.png"]), 2)
            self.assertIn("python-pptx", err.getvalue())


class RenderCjsTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not on PATH")
    def test_render_cjs_syntax_and_mocked_playwright(self) -> None:
        render = SCRIPTS / "render.cjs"
        syntax = subprocess.run(
            ["node", "--check", str(render)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            mock_pw = tmp / "mock_pw.cjs"
            log_file = tmp / "calls.log"
            mock_pw.write_text(
                "const fs = require('fs');\n"
                f"const log = {str(log_file)!r};\n"
                "module.exports = {\n"
                "  chromium: {\n"
                "    async launch() {\n"
                "      return {\n"
                "        version: () => 'mock-1.0',\n"
                "        async newPage() {\n"
                "          return {\n"
                "            async goto(url) { fs.appendFileSync(log, 'goto:' + url + '\\n'); },\n"
                "            async evaluate() { return { n: 2, fontSheet: true, bad: [] }; },\n"
                "            async waitForTimeout() {},\n"
                "            async screenshot({ path }) { fs.appendFileSync(log, 'shot:' + path + '\\n'); },\n"
                "            async close() {},\n"
                "          };\n"
                "        },\n"
                "        async close() {},\n"
                "      };\n"
                "    },\n"
                "  },\n"
                "};\n",
                encoding="utf-8",
            )
            env = dict(os.environ, PLAYWRIGHT_CORE=str(mock_pw), SLIDE_TRIES="2")

            # Empty args exits 2
            empty = subprocess.run(
                ["node", str(render)],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(empty.returncode, 2)

            # --check prints ok
            chk = subprocess.run(
                ["node", str(render), "--check"],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(chk.returncode, 0, chk.stderr)
            self.assertIn("ok mock-1.0", chk.stdout)

            # Handles spaces, uppercase .HTML, and never overwrites non-html input
            slide = tmp / "my slide #1.HTML"
            slide.write_text("<html></html>", encoding="utf-8")
            other = tmp / "slide.txt"
            other.write_text("plain", encoding="utf-8")
            run = subprocess.run(
                ["node", str(render), str(slide), str(other)],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            logged = log_file.read_text(encoding="utf-8")
            self.assertIn("my%20slide%20%231.HTML", logged)
            self.assertIn("my slide #1.png", logged)
            self.assertIn("slide.txt.png", logged)

            # Missing input and directory input fail fast without launching retries
            for bad_input in (tmp / "does-not-exist.html", tmp):
                missing = subprocess.run(
                    ["node", str(render), str(bad_input)],
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                self.assertEqual(missing.returncode, 1)
                self.assertIn("file not found", missing.stderr)

            # Float SLIDE_TRIES is rejected with exit 2
            bad_tries = subprocess.run(
                ["node", str(render), "--check"],
                env=dict(env, SLIDE_TRIES="0.5"),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(bad_tries.returncode, 2)
            self.assertIn("must be integer", bad_tries.stderr)

            # Behavioral font-check test: execute render.cjs's real page.evaluate callback
            # against a stubbed document/location rather than returning a hardcoded dict.
            eval_pw = tmp / "eval_pw.cjs"
            eval_pw.write_text(
                "const links = JSON.parse(process.env.MOCK_LINKS || '[]');\n"
                "const faceSpecs = JSON.parse(process.env.MOCK_FACES || '[]');\n"
                "const failOnShot = process.env.MOCK_FORBID_SHOT === '1';\n"
                "module.exports = {\n"
                "  chromium: {\n"
                "    async launch() {\n"
                "      return {\n"
                "        async newPage() {\n"
                "          return {\n"
                "            async goto() {},\n"
                "            async evaluate(fn, arg) {\n"
                "              const prevDoc = globalThis.document;\n"
                "              const prevLoc = globalThis.location;\n"
                "              const fonts = faceSpecs.map((spec) => ({\n"
                "                family: spec.family,\n"
                "                weight: spec.weight || '400',\n"
                "                status: spec.status || 'loaded',\n"
                "                async load() { return this; },\n"
                "              }));\n"
                "              fonts.ready = Promise.resolve();\n"
                "              globalThis.location = { href: 'file:///slide.html' };\n"
                "              globalThis.document = {\n"
                "                fonts,\n"
                "                querySelectorAll(sel) {\n"
                "                  if (sel !== 'link[rel=\"stylesheet\"]') return [];\n"
                "                  return links.map((href) => ({\n"
                "                    getAttribute: (name) => (name === 'href' ? href : null),\n"
                "                  }));\n"
                "                },\n"
                "              };\n"
                "              try {\n"
                "                return await fn(arg);\n"
                "              } finally {\n"
                "                globalThis.document = prevDoc;\n"
                "                globalThis.location = prevLoc;\n"
                "              }\n"
                "            },\n"
                "            async waitForTimeout() {},\n"
                "            async screenshot() {\n"
                "              if (failOnShot) throw new Error('must not screenshot');\n"
                "            },\n"
                "            async close() {},\n"
                "          };\n"
                "        },\n"
                "        async close() {},\n"
                "      };\n"
                "    },\n"
                "  },\n"
                "};\n",
                encoding="utf-8",
            )

            def run_eval_case(links: list[str], faces: list[dict[str, str]], *, forbid_shot: bool) -> subprocess.CompletedProcess[str]:
                import json as _json

                return subprocess.run(
                    ["node", str(render), str(slide)],
                    env=dict(
                        env,
                        PLAYWRIGHT_CORE=str(eval_pw),
                        SLIDE_TRIES="1",
                        MOCK_LINKS=_json.dumps(links),
                        MOCK_FACES=_json.dumps(faces),
                        MOCK_FORBID_SHOT="1" if forbid_shot else "0",
                    ),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )

            # Loaded CJK face must NOT mask a failed vendored Latin stylesheet (n must count Latin only)
            failed_fonts = run_eval_case(
                ["fonts/g-1234567890.css"],
                [{"family": "Noto Sans SC", "weight": "400", "status": "loaded"}],
                forbid_shot=True,
            )
            self.assertEqual(failed_fonts.returncode, 1, failed_fonts.stdout + failed_fonts.stderr)
            self.assertIn("stylesheet failed", failed_fonts.stdout)

            # Loaded Latin small-caps face (Cormorant SC) alongside CJK passes
            cormorant_ok = run_eval_case(
                ["https://fonts.googleapis.com/css2?family=Cormorant+SC:wght@600&family=Noto+Sans+SC:wght@400"],
                [
                    {"family": "Noto Sans SC", "weight": "400", "status": "loaded"},
                    {"family": "Cormorant SC", "weight": "600", "status": "loaded"},
                ],
                forbid_shot=False,
            )
            self.assertEqual(cormorant_ok.returncode, 0, cormorant_ok.stdout + cormorant_ok.stderr)

            # Unloaded Latin small-caps face (Cormorant SC) fails and reports the face name
            cormorant_bad = run_eval_case(
                ["https://fonts.googleapis.com/css2?family=Cormorant+SC:wght@600&family=Noto+Sans+SC:wght@400"],
                [
                    {"family": "Noto Sans SC", "weight": "400", "status": "loaded"},
                    {"family": "Cormorant SC", "weight": "600", "status": "unloaded"},
                ],
                forbid_shot=True,
            )
            self.assertEqual(cormorant_bad.returncode, 1, cormorant_bad.stdout + cormorant_bad.stderr)
            self.assertIn("Cormorant SC 600", cormorant_bad.stdout)

            # CJK-only Google Fonts stylesheet with no Latin faces passes
            cjk_only = run_eval_case(
                ["https://fonts.googleapis.com/css2?family=Noto+Sans+SC:wght@400"],
                [{"family": "Noto Sans SC", "weight": "400", "status": "loaded"}],
                forbid_shot=False,
            )
            self.assertEqual(cjk_only.returncode, 0, cjk_only.stdout + cjk_only.stderr)

            # Google Fonts CSS v1 pipe-separated Latin|CJK stylesheet still requires Latin faces
            v1_pipe_failed = run_eval_case(
                ["https://fonts.googleapis.com/css?family=Inter|Noto+Sans+SC"],
                [{"family": "Noto Sans SC", "weight": "400", "status": "loaded"}],
                forbid_shot=True,
            )
            self.assertEqual(v1_pipe_failed.returncode, 1, v1_pipe_failed.stdout + v1_pipe_failed.stderr)
            self.assertIn("stylesheet failed", v1_pipe_failed.stdout)


if __name__ == "__main__":
    unittest.main()
