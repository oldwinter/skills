"""Stdlib-only tests for visual-change-proof/scripts/compose-comparison.sh."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "compose-comparison.sh"


def _find_non_wsl_bash() -> str | None:
    resolved = shutil.which("bash")
    if not resolved:
        return None
    if os.name == "nt":
        lowered = resolved.replace("/", "\\").lower()
        if lowered.endswith(("\\system32\\bash.exe", "\\syswow64\\bash.exe")):
            return None
    return resolved


BASH = _find_non_wsl_bash()


class ComposeComparisonTests(unittest.TestCase):
    def test_script_contract_and_lf_line_endings(self) -> None:
        raw = SCRIPT.read_bytes()
        self.assertNotIn(b"\r\n", raw, "compose-comparison.sh must use LF line endings")
        text = raw.decode("utf-8")
        self.assertTrue(text.startswith("#!/usr/bin/env bash\n"))
        self.assertIn("set -euo pipefail", text)
        for subcmd in ("mp4)", "video)", "image)", "verify)"):
            self.assertIn(subcmd, text)

    @unittest.skipUnless(BASH is not None, "requires non-WSL bash")
    def test_bash_syntax_check(self) -> None:
        result = subprocess.run(
            [BASH, "-n", str(SCRIPT)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(os.name == "posix" and BASH is not None, "requires POSIX bash")
    def test_usage_and_mocked_ffmpeg_subcommands(self) -> None:
        with tempfile.TemporaryDirectory(prefix="visual-change-proof-test-") as tmpdir:
            tmp = Path(tmpdir)
            stub_bin = tmp / "bin"
            stub_bin.mkdir()
            log_file = tmp / "calls.log"

            fake_ffmpeg = stub_bin / "ffmpeg"
            fake_ffmpeg.write_text(
                "#!/usr/bin/env bash\n"
                "if [[ \"$*\" == *\"-filters\"* ]]; then\n"
                "  if [[ \"${FAKE_DRAWTEXT:-1}\" == \"1\" ]]; then\n"
                "    printf ' T. drawtext          V->V       Draw text\\n'\n"
                "  fi\n"
                "  exit 0\n"
                "fi\n"
                f"printf 'ffmpeg:%s\\n' \"$*\" >> {str(log_file)!r}\n"
                "exit 0\n",
                encoding="utf-8",
            )
            fake_ffmpeg.chmod(0o755)

            fake_ffprobe = stub_bin / "ffprobe"
            fake_ffprobe.write_text(
                "#!/usr/bin/env bash\n"
                f"printf 'ffprobe:%s\\n' \"$*\" >> {str(log_file)!r}\n"
                "printf 'h264|1920|1080\\n3.50|12345\\n'\n",
                encoding="utf-8",
            )
            fake_ffprobe.chmod(0o755)

            env = dict(os.environ, PATH=f"{stub_bin}{os.pathsep}{os.environ.get('PATH', '')}")

            def run_script(*args: str, custom_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [BASH, str(SCRIPT), *args],
                    env=custom_env if custom_env is not None else env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )

            # Missing or unknown subcommand returns exit 2
            self.assertEqual(run_script().returncode, 2)
            self.assertEqual(run_script("bogus").returncode, 2)
            self.assertEqual(run_script("mp4", "only-one").returncode, 2)
            self.assertEqual(run_script("video", "a", "b").returncode, 2)
            self.assertEqual(run_script("image", "a", "b").returncode, 2)
            self.assertEqual(run_script("verify").returncode, 2)

            # mp4 creates output parent directory and invokes libx264/yuv420p
            mp4_out = tmp / "nested" / "out.mp4"
            res_mp4 = run_script("mp4", str(tmp / "in.webm"), str(mp4_out))
            self.assertEqual(res_mp4.returncode, 0, res_mp4.stderr)
            self.assertTrue(mp4_out.parent.is_dir())

            # video composes side-by-side filter with escaped colon/quote labels
            vid_out = tmp / "panels" / "compare.mp4"
            res_vid = run_script(
                "video",
                str(tmp / "before.webm"),
                str(tmp / "after.webm"),
                str(vid_out),
                "400",
                "BEFORE: old",
                "AFTER: new",
            )
            self.assertEqual(res_vid.returncode, 0, res_vid.stderr)
            self.assertTrue(vid_out.parent.is_dir())

            # image composes side-by-side single frame
            img_out = tmp / "panels" / "panel.png"
            res_img = run_script(
                "image",
                str(tmp / "before.png"),
                str(tmp / "after.png"),
                str(img_out),
                "0",
                "BEFORE",
                "AFTER",
            )
            self.assertEqual(res_img.returncode, 0, res_img.stderr)

            # verify rejects missing and empty files
            self.assertEqual(run_script("verify", str(tmp / "missing.mp4")).returncode, 1)
            empty_file = tmp / "empty.mp4"
            empty_file.write_bytes(b"")
            self.assertEqual(run_script("verify", str(empty_file)).returncode, 1)

            # verify succeeds on non-empty file and prints ffprobe metadata
            good_file = tmp / "good.mp4"
            good_file.write_bytes(b"nonempty")
            res_verify = run_script("verify", str(good_file))
            self.assertEqual(res_verify.returncode, 0, res_verify.stderr)
            self.assertIn("OK:", res_verify.stdout)
            self.assertIn("h264|1920|1080", res_verify.stdout)

            calls = log_file.read_text(encoding="utf-8")
            self.assertIn("libx264", calls)
            self.assertIn("hstack=inputs=2:shortest=0[v]", calls)
            self.assertIn("-frames:v 1", calls)
            self.assertIn("scale=400:-2:flags=lanczos,", calls)
            self.assertIn("scale=trunc(iw/2)*2:trunc(ih/2)*2,", calls)

            # When ffmpeg lacks drawtext, image/video omit drawtext and warn cleanly
            no_drawtext_env = dict(env, FAKE_DRAWTEXT="0")
            log_file.write_text("", encoding="utf-8")
            res_no_dt = run_script(
                "image",
                str(tmp / "before.png"),
                str(tmp / "after.png"),
                str(tmp / "panels" / "panel-no-dt.png"),
                "400",
                "BEFORE",
                "AFTER",
                custom_env=no_drawtext_env,
            )
            self.assertEqual(res_no_dt.returncode, 0, res_no_dt.stderr)
            self.assertNotIn("drawtext=", log_file.read_text(encoding="utf-8"))
            if "drawtext=" in calls:
                self.assertIn("fontfile='", calls)
                self.assertIn("omitting header text labels", res_no_dt.stderr)

            # Missing ffmpeg exits 1 with clear error message
            minimal_env = dict(os.environ, PATH="/nonexistent-dir-only")
            res_missing = run_script("mp4", "a.webm", "b.mp4", custom_env=minimal_env)
            self.assertEqual(res_missing.returncode, 1)
            self.assertIn("Missing required command: ffmpeg", res_missing.stderr)


if __name__ == "__main__":
    unittest.main()
