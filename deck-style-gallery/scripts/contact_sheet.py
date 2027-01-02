#!/usr/bin/env python3
"""Tile slide PNGs into one 2-column contact sheet for side-by-side review.

    python3 contact_sheet.py sheet.png a.png b.png c.png d.png
"""

from __future__ import annotations

import sys

W, H, GAP = 1600, 900, 20


def sheet_size(count: int) -> tuple[int, int]:
    if count < 1:
        raise ValueError("need at least one input image")
    rows = (count + 1) // 2
    return W * 2 + GAP, rows * H + (rows - 1) * GAP


def tile_origin(index: int) -> tuple[int, int]:
    return (index % 2) * (W + GAP), (index // 2) * (H + GAP)


def build_sheet(out: str, imgs: list[str]) -> None:
    from PIL import Image

    resampling = getattr(Image, "Resampling", Image).LANCZOS
    sheet = Image.new("RGB", sheet_size(len(imgs)), "#888")
    for i, path in enumerate(imgs):
        with Image.open(path) as opened:
            tile = opened.convert("RGB").resize((W, H), resampling)
        sheet.paste(tile, tile_origin(i))
    sheet.save(out)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    args = sys.argv[1:] if argv is None else argv
    if len(args) < 2:
        print("usage: python3 contact_sheet.py sheet.png slide-1.png [slide-2.png ...]", file=sys.stderr)
        return 2
    out, imgs = args[0], args[1:]
    try:
        build_sheet(out, imgs)
    except ModuleNotFoundError:
        print("contact_sheet: Pillow (PIL) is required; install it in a venv first", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"contact_sheet: {exc}", file=sys.stderr)
        return 2
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
