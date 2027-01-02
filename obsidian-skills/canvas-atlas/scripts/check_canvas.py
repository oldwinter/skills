#!/usr/bin/env python3
"""Read-only validation of native Canvas files and their vault-local references."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, NoReturn

REQUIRED_FIELDS = {"text": "text", "file": "file", "link": "url", "group": None}
SIDES = frozenset({"top", "right", "bottom", "left"})
ENDS = frozenset({"none", "arrow"})
COLOR_RE = re.compile(r"[1-6]|#[0-9a-fA-F]{6}")
WIKILINK_RE = re.compile(r"(!?)\[\[((?:[^\]\n]|\](?!\]))+)\]\]")
# CommonMark §4.5: backtick fence info strings cannot contain backticks.
FENCE_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}(?=[^`]*$)|~{3,})")


def reject_constant(value: str) -> NoReturn:
    raise ValueError(f"Nonstandard JSON constant: {value}")


def _strip_inline_code(line: str) -> str:
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        if line[i] != "`":
            out.append(line[i])
            i += 1
            continue
        j = i
        while j < n and line[j] == "`":
            j += 1
        ticks = line[i:j]
        close = line.find(ticks, j)
        while close != -1 and (
            (close > 0 and line[close - 1] == "`")
            or (close + len(ticks) < n and line[close + len(ticks)] == "`")
        ):
            close = line.find(ticks, close + len(ticks))
        if close == -1:
            out.append(ticks)
            i = j
        else:
            i = close + len(ticks)
    return "".join(out)


def strip_code(text: str) -> str:
    """Remove fenced code blocks and inline code spans before scanning wikilinks."""
    lines: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    for line in text.splitlines():
        if fence_char is None:
            match = FENCE_OPEN_RE.match(line)
            if match:
                marker = match.group(1)
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            lines.append(_strip_inline_code(line))
        else:
            # CommonMark §4.5: closing fences may be indented by at most 3 spaces.
            if re.match(r"^[ \t]{0,3}" + re.escape(fence_char) + "{" + str(fence_len) + r",}[ \t]*$", line):
                fence_char = None
                fence_len = 0
    return "\n".join(lines)


def _resolve_reference(
    root: Path, reference: str, *, allow_md_fallback: bool = True
) -> tuple[Path | None, str | None]:
    """Resolve a vault-local file or wikilink reference without mutating the filesystem."""
    if not reference:
        return None, "empty file reference"
    if "\0" in reference:
        return None, "NUL character in file reference"
    if (
        Path(reference).is_absolute()
        or reference.startswith(("/", "\\"))
        or re.match(r"^[A-Za-z]:", reference)
    ):
        return None, f"reference outside vault: {reference}"
    try:
        target = (root / reference).resolve()
        in_vault = target.is_relative_to(root)
        exists = target.is_file() if in_vault else False
    except OSError as exc:
        return None, f"unreadable file reference {reference}: {exc}"
    if not in_vault:
        return None, f"reference outside vault: {reference}"
    if not exists and allow_md_fallback and target.suffix.lower() not in (".md", ".canvas"):
        try:
            md_target = Path(f"{target}.md").resolve()
            if not md_target.is_relative_to(root):
                return None, f"reference outside vault: {reference}"
            if md_target.is_file():
                target = md_target
                exists = True
        except OSError:
            pass
    if not exists:
        return None, f"missing file: {reference}"
    return target, None


def validate_canvases(vault: Path, files: list[Path]) -> dict[str, Any]:
    """Validate one or more .canvas files and all transitively referenced canvases."""
    root = vault.resolve()
    errors: list[str] = []
    pending: list[Path] = []
    for item in files:
        try:
            pending.append((root / item).resolve())
        except OSError as exc:
            errors.append(f"Invalid canvas path {item}: {exc}")

    loaded: set[Path] = set()
    embeds: dict[Path, set[Path]] = {}
    counts = {"canvases": 0, "nodes": 0, "edges": 0, "references": 0}

    while pending:
        filename = pending.pop()
        if filename in loaded:
            continue
        loaded.add(filename)
        if not filename.is_relative_to(root):
            errors.append(f"Canvas outside vault: {filename}")
            continue
        location = filename.relative_to(root).as_posix()
        try:
            data = json.loads(filename.read_text(encoding="utf-8-sig"), parse_constant=reject_constant)
        except (OSError, UnicodeError, ValueError) as exc:
            errors.append(f"{location}: {exc}")
            continue
        if not isinstance(data, dict):
            errors.append(f"{location}: root must be an object")
            continue
        nodes, edges = data.get("nodes", []), data.get("edges", [])
        if not isinstance(nodes, list) or not isinstance(edges, list):
            errors.append(f"{location}: nodes and edges must be arrays")
            continue
        counts["canvases"] += 1
        counts["nodes"] += len(nodes)
        counts["edges"] += len(edges)
        ids: set[str] = set()
        node_ids: set[str] = set()
        references: list[tuple[str, bool, bool, str]] = []
        embeds[filename] = set()

        for kind, items in (("node", nodes), ("edge", edges)):
            for index, item in enumerate(items):
                at = f"{location} {kind}[{index}]"
                if not isinstance(item, dict):
                    errors.append(f"{at}: must be an object")
                    continue
                identifier = item.get("id")
                if not isinstance(identifier, str) or not identifier or identifier in ids:
                    errors.append(f"{at}: missing or duplicate id")
                else:
                    ids.add(identifier)
                    if kind == "node":
                        node_ids.add(identifier)
                if "color" in item and (
                    not isinstance(item["color"], str) or not COLOR_RE.fullmatch(item["color"])
                ):
                    errors.append(f"{at}: invalid color")
                if kind == "edge":
                    for key in ("fromNode", "toNode"):
                        if not isinstance(item.get(key), str) or item[key] not in node_ids:
                            errors.append(f"{at}: dangling {key}")
                    for key in ("fromSide", "toSide"):
                        if key in item and (not isinstance(item[key], str) or item[key] not in SIDES):
                            errors.append(f"{at}: invalid {key}")
                    for key in ("fromEnd", "toEnd"):
                        if key in item and (not isinstance(item[key], str) or item[key] not in ENDS):
                            errors.append(f"{at}: invalid {key}")
                    continue

                for key in ("x", "y", "width", "height"):
                    value = item.get(key)
                    if (
                        type(value) not in (int, float)
                        or not -sys.float_info.max <= value <= sys.float_info.max
                        or (key in ("width", "height") and value <= 0)
                    ):
                        errors.append(f"{at}: invalid {key}")
                node_type = item.get("type")
                if not isinstance(node_type, str) or node_type not in REQUIRED_FIELDS:
                    errors.append(f"{at}: invalid node type")
                    continue
                req_key = REQUIRED_FIELDS[node_type]
                if req_key is not None and not isinstance(item.get(req_key), str):
                    errors.append(f"{at}: missing string {req_key}")
                    continue
                if node_type == "link":
                    if not item["url"].strip():
                        errors.append(f"{at}: empty url")
                elif node_type == "file":
                    references.append((item["file"], True, False, at))
                    if "subpath" in item and (
                        not isinstance(item["subpath"], str)
                        or not item["subpath"].startswith("#")
                        or len(item["subpath"].strip()) <= 1
                    ):
                        errors.append(f"{at}: invalid subpath")
                elif node_type == "text":
                    for match in WIKILINK_RE.finditer(strip_code(item["text"])):
                        target_str = re.split(r"\\?\|", match[2], maxsplit=1)[0].split("#", 1)[0].strip()
                        if target_str:
                            references.append((target_str, bool(match[1]), True, at))

        for reference, embedded, allow_md_fallback, at in references:
            counts["references"] += 1
            target, ref_err = _resolve_reference(root, reference, allow_md_fallback=allow_md_fallback)
            if ref_err is not None:
                errors.append(f"{at}: {ref_err}")
                continue
            assert target is not None
            if target.suffix.lower() == ".canvas":
                pending.append(target)
                if embedded:
                    embeds[filename].add(target)

    for origin in sorted(embeds):
        stack = list(embeds[origin])
        seen: set[Path] = set()
        while stack:
            target = stack.pop()
            if target == origin:
                errors.append(f"{origin.relative_to(root).as_posix()}: cyclic Canvas embedding")
                break
            if target not in seen:
                seen.add(target)
                stack.extend(embeds.get(target, ()))

    return {"valid": not errors, **counts, "errors": errors}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, required=True, help="Root used by file nodes")
    parser.add_argument("files", type=Path, nargs="+", help="Canvas paths, relative to vault")
    args = parser.parse_args(argv)
    report = validate_canvases(args.vault, args.files)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
