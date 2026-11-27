"""Shared repository governance primitives for oldwinter/skills.

Single source of truth for discovering published skills, parsing SKILL.md
frontmatter and agents/openai.yaml metadata, validating relative Markdown
links across published docs, and discovering skill test suites.

Standard library only; compatible with Python >= 3.9 across POSIX and Windows.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
FENCE_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
LINK_RE = re.compile(r"\[[^\]]*\]\(\s*([^)\s]+)(?:\s+[^)]*)?\)")
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
YAML_KEY_RE = re.compile(r"^( *)([A-Za-z0-9_-]+):(?:[ \t]+(.*))?$")
DESCRIPTION_LIMIT = 1024
BLOCK_SCALARS = frozenset({">", ">-", ">+", "|", "|-", "|+"})
YAML_INDICATORS = frozenset({"[", "{", "*", "&", "!", "%", "@", "`"})
SKIP_DIR_NAMES = frozenset({"__pycache__"})


@dataclass
class FrontmatterResult:
    name: str | None = None
    description: str | None = None
    manual: bool | None = None
    errors: list[str] = field(default_factory=list)


def is_hidden_name(name: str) -> bool:
    return name.startswith(".")


def iter_public_files(repo: Path) -> Iterator[Path]:
    """Yield publishable files under repo, pruning hidden trees and __pycache__."""
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = sorted(
            name for name in dirnames if not is_hidden_name(name) and name not in SKIP_DIR_NAMES
        )
        for filename in sorted(filenames):
            if not is_hidden_name(filename):
                yield Path(dirpath) / filename


def discover_skills(repo: Path) -> list[Path]:
    """Return sorted published skill directories (containing SKILL.md, excluding repo root)."""
    dirs: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = sorted(
            name for name in dirnames if not is_hidden_name(name) and name not in SKIP_DIR_NAMES
        )
        current = Path(dirpath)
        if "SKILL.md" in filenames and current != repo:
            dirs.append(current)
    return sorted(dirs)


def discover_skill_test_dirs(repo: Path) -> list[Path]:
    """Return sorted `<skill>/tests` directories belonging to published skills."""
    return [skill_dir / "tests" for skill_dir in discover_skills(repo) if (skill_dir / "tests").is_dir()]


def read_utf8_optional(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def read_utf8_strict(path: Path) -> tuple[str | None, str | None]:
    try:
        return path.read_text(encoding="utf-8"), None
    except (UnicodeDecodeError, OSError) as exc:
        return None, str(exc)


def _strip_unquoted_comment(raw: str) -> str:
    """Strip trailing `# ...` YAML comment from an unquoted scalar."""
    for idx, ch in enumerate(raw):
        if ch == "#" and (idx == 0 or raw[idx - 1] in (" ", "\t")):
            return raw[:idx].rstrip(" \t")
    return raw.rstrip(" \t")


def parse_yaml_scalar(raw: str) -> tuple[str | None, bool, str | None]:
    """Parse a single-line YAML scalar (plain, double-quoted, or single-quoted).

    Returns `(value, quoted, error)`. Rejects unclosed quotes, mismatched
    quotes, unescaped quotes, and trailing non-comment text after a closing quote.
    """
    text = raw.strip(" \t")
    if not text:
        return "", False, None

    if text[0] == '"':
        chars: list[str] = []
        i = 1
        closed = False
        while i < len(text):
            ch = text[i]
            if ch == "\\" and i + 1 < len(text):
                chars.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                closed = True
                i += 1
                break
            chars.append(ch)
            i += 1
        if not closed:
            return None, True, "unterminated double-quoted scalar"
        tail = text[i:].strip(" \t")
        if tail and not tail.startswith("#"):
            return None, True, "unexpected text after closing quote"
        return "".join(chars), True, None

    if text[0] == "'":
        chars = []
        i = 1
        closed = False
        while i < len(text):
            ch = text[i]
            if ch == "'":
                if i + 1 < len(text) and text[i + 1] == "'":
                    chars.append("'")
                    i += 2
                    continue
                closed = True
                i += 1
                break
            chars.append(ch)
            i += 1
        if not closed:
            return None, True, "unterminated single-quoted scalar"
        tail = text[i:].strip(" \t")
        if tail and not tail.startswith("#"):
            return None, True, "unexpected text after closing quote"
        return "".join(chars), True, None

    cleaned = _strip_unquoted_comment(text)
    return cleaned, False, None


def parse_skill_frontmatter(content: str, skill_dir_name: str, rel: Path) -> FrontmatterResult:
    """Validate and extract SKILL.md frontmatter fields."""
    res = FrontmatterResult()
    lines = content.splitlines()
    if not lines or lines[0] != "---":
        res.errors.append(f"missing frontmatter: {rel}")
        return res

    close_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx] == "---":
            close_idx = idx
            break
    if close_idx is None:
        res.errors.append(f"unterminated frontmatter: {rel}")
        return res

    fields: dict[str, str] = {}
    block_lines = lines[1:close_idx]
    prev_key: str | None = None
    for line in block_lines:
        if not line.strip() or line.lstrip(" \t").startswith("#"):
            continue
        if line[0] in (" ", "\t"):
            if prev_key == "description" and fields.get("description", "").strip() in BLOCK_SCALARS:
                continue  # already reported as block-scalar description below
            res.errors.append(f"multiline or indented frontmatter line: {rel}")
            continue
        match = re.match(r"^([A-Za-z0-9_-]+):(?:[ \t]+(.*))?$", line)
        if not match:
            res.errors.append(f"malformed frontmatter line: {rel}")
            prev_key = None
            continue
        key = match.group(1)
        val = match.group(2) if match.group(2) is not None else ""
        if key in fields:
            res.errors.append(f"duplicate frontmatter key '{key}': {rel}")
            prev_key = key
            continue
        fields[key] = val
        prev_key = key

    if "disable_model_invocation" in fields:
        res.errors.append(
            f"typo in frontmatter key 'disable_model_invocation' (use hyphenated disable-model-invocation): {rel}"
        )

    # Validate name
    if "name" not in fields or not fields["name"].strip():
        res.errors.append(f"missing or multiline name: {rel}")
    else:
        name_val, _, name_err = parse_yaml_scalar(fields["name"])
        if name_err or not name_val:
            res.errors.append(f"missing or multiline name: {rel}")
        else:
            res.name = name_val
            if name_val != skill_dir_name:
                res.errors.append(f"frontmatter name mismatch: {rel}: {name_val} != {skill_dir_name}")
            if not NAME_RE.match(name_val):
                res.errors.append(f"invalid skill name: {rel}: {name_val}")

    # Validate description
    if "description" not in fields or not fields["description"].strip():
        res.errors.append(f"missing description: {rel}")
    else:
        raw_desc = fields["description"].strip(" \t")
        desc_val, quoted, desc_err = parse_yaml_scalar(raw_desc)
        if desc_err is not None:
            res.errors.append(f"invalid description scalar ({desc_err}): {rel}")
        elif not desc_val:
            res.errors.append(f"missing description: {rel}")
        elif not quoted and desc_val.split()[0] in BLOCK_SCALARS:
            res.errors.append(f"block-scalar description: {rel}")
        elif not quoted and (": " in desc_val or desc_val.endswith(":")):
            # Plain YAML scalars with ': ' parse as nested mappings and cause
            # the skills installer CLI to skip the skill silently.
            res.errors.append(f"unquoted description with ': ' (invalid YAML, skipped by installers): {rel}")
        elif not quoted and desc_val[0] in YAML_INDICATORS:
            res.errors.append(f"unquoted description starts with YAML indicator '{desc_val[0]}': {rel}")
        elif "<" in desc_val or ">" in desc_val:
            res.errors.append(f"angle bracket in description: {rel}")
        elif len(desc_val) > DESCRIPTION_LIMIT:
            res.errors.append(f"description too long: {rel}: {len(desc_val)} > {DESCRIPTION_LIMIT} chars")
        else:
            res.description = desc_val

    # Validate disable-model-invocation (always checked even if description failed)
    if "disable-model-invocation" in fields:
        marker_val, _, marker_err = parse_yaml_scalar(fields["disable-model-invocation"])
        if marker_err or (marker_val or "").lower() != "true":
            res.errors.append(f"disable-model-invocation must be true when present: {rel}")
            res.manual = None
        else:
            res.manual = True
    else:
        res.manual = False

    return res


def parse_openai_yaml_subset(text: str) -> tuple[dict[str, object] | None, str | None]:
    """Parse the flat agents/openai.yaml subset strictly.

    Accepts nested mappings, single-line scalars, blank lines, and `#` comments.
    Rejects tabs, indented keys under scalars, inconsistent sibling indentation,
    duplicate keys, invalid quoted scalars, and unquoted ': ' in scalars.
    """
    root: dict[str, object] = {}
    # Stack items: (mapping_indent, dict_obj, expected_child_indent_or_None)
    stack: list[list[object]] = [[-1, root, None]]

    for lineno, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip(" \t").startswith("#"):
            continue
        if "\t" in line:
            return None, f"line {lineno}: tab character not allowed"
        match = YAML_KEY_RE.match(line)
        if not match:
            return None, f"line {lineno}: invalid syntax"
        indent = len(match.group(1))
        key = match.group(2)
        raw_val = match.group(3)

        # Unwind stack to matching ancestor level
        while len(stack) > 1 and indent <= int(stack[-1][0]):
            stack.pop()

        parent_indent = int(stack[-1][0])
        parent_dict = stack[-1][1]
        expected_child = stack[-1][2]
        assert isinstance(parent_dict, dict)

        if indent <= parent_indent:
            return None, f"line {lineno}: invalid indentation"
        if expected_child is None:
            stack[-1][2] = indent
        elif indent != expected_child:
            return None, f"line {lineno}: inconsistent indentation"

        if key in parent_dict:
            return None, f"line {lineno}: duplicate key '{key}'"

        if raw_val is None or not raw_val.strip(" \t"):
            child: dict[str, object] = {}
            parent_dict[key] = child
            stack.append([indent, child, None])
            continue

        val_str = raw_val.strip(" \t")
        if val_str.startswith("#"):
            child = {}
            parent_dict[key] = child
            stack.append([indent, child, None])
            continue

        scalar, quoted, err = parse_yaml_scalar(val_str)
        if err is not None:
            return None, f"line {lineno}: {err}"
        if not quoted and scalar and (": " in scalar or scalar.endswith(":")):
            return None, f"line {lineno}: unquoted ': ' in scalar"
        if not quoted and scalar and scalar.split()[0] in BLOCK_SCALARS:
            return None, f"line {lineno}: block scalar not allowed"
        parent_dict[key] = scalar if scalar is not None else ""

    return root, None


def _strip_inline_code(line: str) -> str:
    """Remove Markdown inline code spans (`...`, ``...``) from a single line."""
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
        if close == -1:
            out.append(ticks)
            i = j
        else:
            # Make sure we didn't match part of a longer run of backticks
            end = close + len(ticks)
            while close != -1 and (
                (close > 0 and line[close - 1] == "`")
                or (end < n and line[end] == "`")
            ):
                close = line.find(ticks, end)
                end = close + len(ticks) if close != -1 else -1
            if close == -1:
                out.append(ticks)
                i = j
            else:
                i = end
    return "".join(out)


def extract_markdown_prose(content: str) -> str:
    """Return Markdown text minus fenced code blocks and inline code spans."""
    lines: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    for line in content.splitlines():
        if fence_char is None:
            m = FENCE_OPEN_RE.match(line)
            if m:
                marker = m.group(1)
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            lines.append(_strip_inline_code(line))
        else:
            stripped = line.lstrip(" \t")
            if (
                stripped
                and stripped[0] == fence_char
                and len(stripped.rstrip(" \t")) >= fence_len
                and set(stripped.rstrip(" \t")) == {fence_char}
            ):
                fence_char = None
                fence_len = 0
    return "\n".join(lines)


def relative_link_target(target: str) -> str | None:
    """Return the local relative path of a Markdown link target, or None to ignore it."""
    if not target or target.startswith("#"):
        return None
    if "<" in target or ">" in target:
        return None  # placeholder such as references/<name>.md
    if "{{" in target and "}}" in target:
        return None  # mustache template placeholder such as {{rulesPath}}
    if SCHEME_RE.match(target) or target.startswith("/"):
        return None  # absolute URL or absolute filesystem path
    local = target.split("#", 1)[0].split("?", 1)[0]
    return unquote(local) if local else None


def path_exists_case_sensitive(root: Path, target: Path) -> bool:
    """Verify target exists under root with exact filename casing on every component."""
    try:
        resolved_root = root.resolve()
        resolved_target = target.resolve()
    except OSError:
        return False
    if not resolved_target.exists():
        return False
    try:
        rel = resolved_target.relative_to(resolved_root)
    except ValueError:
        return False

    # Also validate the requested (unnormalized-case) relative path segments from root
    # when target is specified relative to root without case folding.
    norm = Path(os.path.normpath(str(target)))
    norm_rel = None
    for base in (Path(os.path.normpath(str(root))), Path(os.path.normpath(str(resolved_root)))):
        try:
            norm_rel = norm.relative_to(base)
            break
        except ValueError:
            continue
    if norm_rel is None:
        norm_rel = rel

    current = resolved_root
    for part in norm_rel.parts:
        try:
            names = {entry.name for entry in current.iterdir()}
        except OSError:
            return False
        if part not in names:
            return False
        current = current / part
    return True


def check_markdown_links(md_path: Path, repo: Path, content: str) -> list[str]:
    """Return error strings for any broken or escaping relative links in md_path."""
    errors: list[str] = []
    rel = md_path.relative_to(repo).as_posix()
    resolved_repo = repo.resolve()
    for match in LINK_RE.finditer(extract_markdown_prose(content)):
        raw_target = match.group(1)
        local = relative_link_target(raw_target)
        if local is None:
            continue
        candidate = (resolved_repo / md_path.relative_to(repo)).parent / local
        try:
            resolved_candidate = candidate.resolve()
        except OSError:
            errors.append(f"missing relative link: {rel}: {raw_target}")
            continue
        try:
            resolved_candidate.relative_to(resolved_repo)
        except ValueError:
            errors.append(f"relative link escapes repo: {rel}: {raw_target}")
            continue
        if not path_exists_case_sensitive(resolved_repo, candidate):
            errors.append(f"missing relative link: {rel}: {raw_target}")
    return errors
