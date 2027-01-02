#!/usr/bin/env python3
"""Download the Latin web fonts each slide pulls from Google Fonts into ./fonts
and rewrite the <link> tags to the local copy, so renders stop depending on the
network. CJK families stay on Google Fonts: their subsets are large and a
failure falls back to a local Noto CJK face that looks the same.

    python3 vendor_fonts.py slide-1.html slide-2.html ...
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130 Safari/537.36"}
TAG = re.compile(
    r'<link\b(?=[^>]*\brel=["\']stylesheet["\'])[^>]*\bhref=(["\'])(https://fonts\.googleapis\.com/css2?\?[^"\']+)\1[^>]*>',
    re.IGNORECASE,
)
# Match CJK families without misclassifying Latin small-caps fonts (e.g. "Cormorant SC").
CJK = re.compile(
    r"\b(CJK|JP|KR|HK)\b"
    r"|\b(?:Sans|Serif|Mono|Hei|Song|Kai|FangSong|Ming)\s+(?:SC|TC)\b"
    r"|(?:Source\s+Han|PingFang|Hiragino|Microsoft\s+YaHei"
    r"|HarmonyOS\s+Sans|WenQuanYi|ZCOOL|LXGW|MiSans|Alibaba"
    r"|Ma\s+Shan\s+Zheng|Long\s+Cang|Zhi\s+Mang\s+Xing|SimHei|SimSun)",
    re.IGNORECASE,
)
URL_RE = re.compile(r"url\(['\"]?(https://[^)'\"]+)['\"]?\)")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _atomic_write_text(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"))


def fetch(url: str) -> bytes:
    err: Exception | None = None
    for attempt in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                raise SystemExit(f"download failed (HTTP {e.code}): {url}") from e
            err = e
        except OSError as e:
            err = e
        if attempt < 4:
            time.sleep(0.25 * (attempt + 1))
    raise SystemExit(f"download failed: {url}: {err}")


def css_url(families: list[str]) -> str:
    q = "&".join("family=" + urllib.parse.quote(f.replace(" ", "+"), safe=":,;@.+") for f in families)
    return f"https://fonts.googleapis.com/css2?{q}&display=swap"


def is_cjk_family(family: str) -> bool:
    base = family.split(":", 1)[0].replace("+", " ")
    return bool(CJK.search(base))


def vendor(families: list[str], fonts_dir: Path) -> str:
    url = css_url(families)
    name = "g-" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:10] + ".css"
    css_path = fonts_dir / name
    if not css_path.exists():
        css = fetch(url).decode("utf-8")
        keep: list[str] = []
        for subset, block in re.findall(r"/\*\s*([\w-]+)\s*\*/\s*(@font-face\s*\{.*?\})", css, re.S):
            if subset not in ("latin", "latin-ext"):
                continue
            src_match = URL_RE.search(block)
            if not src_match:
                continue
            src = src_match.group(1)
            woff = "g-" + hashlib.sha1(src.encode("utf-8")).hexdigest()[:12] + ".woff2"
            woff_path = fonts_dir / woff
            if not woff_path.exists():
                _atomic_write_bytes(woff_path, fetch(src))
            keep.append(block.replace(src, woff).replace("font-display: swap", "font-display: block"))
        if not keep:
            raise SystemExit(f"vendor_fonts: no latin/latin-ext @font-face blocks found in {url}")
        _atomic_write_text(css_path, "\n".join(keep) + "\n")
    return f"fonts/{name}"


def vendor_html_file(html_path: Path) -> bool:
    text = html_path.read_text(encoding="utf-8")
    fonts_dir = html_path.parent / "fonts"

    def swap(match: re.Match[str]) -> str:
        raw_url = match.group(2).replace("&amp;", "&")
        parsed = urllib.parse.urlsplit(raw_url)
        raw_fams = [v for k, v in urllib.parse.parse_qsl(parsed.query) if k == "family"]
        fams: list[str] = []
        for raw_fam in raw_fams:
            if parsed.path.rstrip("/").endswith("/css"):
                for part in raw_fam.split("|"):
                    base = part.split(":", 1)[0].strip()
                    if base:
                        fams.append(base)
            elif raw_fam:
                fams.append(raw_fam)
        latin = [f for f in fams if not is_cjk_family(f)]
        if not latin:
            return match.group(0)
        cjk = [f for f in fams if is_cjk_family(f)]
        tags = [f'<link rel="stylesheet" href="{vendor(latin, fonts_dir)}">']
        if cjk:
            tags.append(f'<link rel="stylesheet" href="{css_url(cjk).replace("&", "&amp;")}">')
        return "".join(tags)

    updated = TAG.sub(swap, text)
    if updated != text:
        _atomic_write_text(html_path, updated)
        return True
    return False


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print("usage: python3 vendor_fonts.py slide-1.html [slide-2.html ...]", file=sys.stderr)
        return 2
    for raw in args:
        html = Path(raw)
        if not html.is_file():
            print(f"vendor_fonts: file not found: {html}", file=sys.stderr)
            return 2
        try:
            if vendor_html_file(html):
                print(f"{html}: vendored")
        except (OSError, UnicodeError) as exc:
            print(f"vendor_fonts: cannot process {html}: {exc}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
