#!/usr/bin/env python3
"""Wrap rendered slide PNGs into a 16:9 PPTX, one full-bleed image per slide.
Text is not editable in the result: edit the HTML, re-render, rebuild.

    python3 build_pptx.py deck.pptx slide-1.png slide-2.png ...
"""

from __future__ import annotations

import sys

SLIDE_WIDTH_INCHES = 40 / 3  # exact 16:9 (12192000 EMU)
SLIDE_HEIGHT_INCHES = 7.5    # exact 16:9 (6858000 EMU)


def build_deck(out: str, slides: list[str]) -> None:
    from pptx import Presentation
    from pptx.util import Inches

    if not slides:
        raise ValueError("need at least one slide PNG")
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(SLIDE_WIDTH_INCHES), Inches(SLIDE_HEIGHT_INCHES)
    for png in slides:
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        slide.shapes.add_picture(png, 0, 0, prs.slide_width, prs.slide_height)
    prs.save(out)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    args = sys.argv[1:] if argv is None else argv
    if len(args) < 2:
        print("usage: python3 build_pptx.py deck.pptx slide-1.png [slide-2.png ...]", file=sys.stderr)
        return 2
    out, slides = args[0], args[1:]
    try:
        build_deck(out, slides)
    except ModuleNotFoundError:
        print("build_pptx: python-pptx is required; install it in a venv first", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"build_pptx: {exc}", file=sys.stderr)
        return 2
    print(out, len(slides), "slides")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
