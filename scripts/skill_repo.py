"""Shared repository governance primitives for oldwinter/skills.

Single source of truth for discovering published skills, parsing SKILL.md
frontmatter and agents/openai.yaml metadata, validating relative Markdown
links (including per-skill self-containment) across published docs, loading
extensionless governance scripts, and discovering skill test suites.

Standard library only; compatible with Python >= 3.9 across POSIX and Windows.
"""

from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import os
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from urllib.parse import unquote

NAME_RE = re.compile(r"^(?!.*--)[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
# CommonMark §4.5: backtick fence info strings cannot contain backticks.
FENCE_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}(?=[^`]*$)|~{3,})")
REF_LINK_DEF_RE = re.compile(r"^[ \t]{0,3}\[[^\]]+\]:[ \t]*(?:<([^>\n]+)>|(\S+))")
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
YAML_KEY_RE = re.compile(r"^( *)([A-Za-z0-9_-]+):(?:[ \t]+(.*))?$")
BLOCK_SCALAR_RE = re.compile(r"^[>|][+-]?\d*[+-]?$")
COLON_SPACE_RE = re.compile(r":[ \t]")
DESCRIPTION_LIMIT = 1024
YAML_INDICATORS = frozenset({"[", "{", "*", "&", "!", "%", "@", "`"})
SKIP_DIR_NAMES = frozenset({"__pycache__", "node_modules"})
ALLOWED_FRONTMATTER_KEYS = frozenset(
    {
        "name",
        "description",
        "disable-model-invocation",
        "license",
        "compatibility",
        "metadata",
        "allowed-tools",
    }
)
ASSET_SUBDIRS = ("references", "scripts", "templates", "examples", "rules")
BACKTICK_ASSET_RE = re.compile(
    r"^(?:\.\./[a-z0-9-]+/)?(?:references|scripts|templates|examples|rules)/[A-Za-z0-9._/-]+$"
)
SAFE_ENV_TEMPLATES = frozenset({".env.example", ".env.sample", ".env.template", ".env.dist"})
ENV_PRUNE_DIRS = frozenset({".git", ".scratch", ".venv", "venv", "node_modules", "__pycache__"})

# ADR-001: Per-skill self-containment. Only the loop-* bundle shares sibling
# relative links into ../loop-kit/; all other published skills are standalone.
CROSS_SKILL_LINK_ALLOWLIST: dict[str, frozenset[str]] = {
    "loop-triage-github": frozenset({"loop-kit"}),
    "loop-watch-social": frozenset({"loop-kit"}),
    "loop-nightly-review": frozenset({"loop-kit"}),
}


@dataclass
class FrontmatterResult:
    name: str | None = None
    description: str | None = None
    manual: bool | None = None
    errors: list[str] = field(default_factory=list)


def reconfigure_stdio() -> None:
    """Ensure stdout/stderr use UTF-8 with replacement (prevents Windows CP1252 crashes)."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def load_script_module(path: Path, name: str) -> ModuleType:
    """Import an extensionless Python governance script by file path."""
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load module {name!r} from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def is_hidden_name(name: str) -> bool:
    return name.startswith(".")


def _walk_public(repo: Path, *, prune_skill_subdirs: bool = False) -> Iterator[tuple[Path, list[str]]]:
    """Walk publishable directories under repo, pruning hidden trees and SKIP_DIR_NAMES."""
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = sorted(
            name for name in dirnames if not is_hidden_name(name) and name not in SKIP_DIR_NAMES
        )
        current = Path(dirpath)
        visible_files = sorted(f for f in filenames if not is_hidden_name(f))
        if prune_skill_subdirs and "SKILL.md" in visible_files and current != repo:
            # Never descend into a skill's tests/ or examples/ looking for nested skills.
            dirnames[:] = []
        yield current, visible_files


def iter_public_files(repo: Path) -> Iterator[Path]:
    """Yield publishable files under repo, pruning hidden trees and SKIP_DIR_NAMES."""
    for current, filenames in _walk_public(repo):
        for filename in filenames:
            yield current / filename


def discover_skills(repo: Path) -> list[Path]:
    """Return sorted published skill directories (containing SKILL.md, excluding repo root)."""
    dirs: list[Path] = []
    for current, filenames in _walk_public(repo, prune_skill_subdirs=True):
        if "SKILL.md" in filenames and current != repo:
            dirs.append(current)
    return sorted(dirs)


def find_duplicate_skill_names(skill_dirs: list[Path]) -> list[tuple[str, list[Path]]]:
    """Return sorted `(name, paths)` pairs for any basename appearing more than once."""
    by_name: dict[str, list[Path]] = {}
    for path in skill_dirs:
        by_name.setdefault(path.name, []).append(path)
    return [(name, paths) for name, paths in sorted(by_name.items()) if len(paths) > 1]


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


def _has_unquoted_comment(raw: str) -> bool:
    for idx, ch in enumerate(raw):
        if ch == "#" and (idx == 0 or raw[idx - 1] in (" ", "\t")):
            return True
    return False


def _strip_unquoted_comment(raw: str) -> str:
    """Strip trailing `# ...` YAML comment from an unquoted scalar."""
    for idx, ch in enumerate(raw):
        if ch == "#" and (idx == 0 or raw[idx - 1] in (" ", "\t")):
            return raw[:idx].rstrip(" \t")
    return raw.rstrip(" \t")


def parse_yaml_scalar(raw: str) -> tuple[str | None, bool, str | None]:
    """Parse a single-line YAML scalar (plain, double-quoted, or single-quoted).

    Returns `(value, quoted, error)`. Rejects unclosed quotes, mismatched
    quotes, unescaped quotes, and trailing non-comment text (or `#` without
    preceding whitespace) after a closing quote.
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
        raw_tail = text[i:]
        if raw_tail.strip(" \t"):
            if raw_tail[0] not in (" ", "\t") or not raw_tail.lstrip(" \t").startswith("#"):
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
        raw_tail = text[i:]
        if raw_tail.strip(" \t"):
            if raw_tail[0] not in (" ", "\t") or not raw_tail.lstrip(" \t").startswith("#"):
                return None, True, "unexpected text after closing quote"
        return "".join(chars), True, None

    cleaned = _strip_unquoted_comment(text)
    return cleaned, False, None


def _is_block_scalar_header(val: str) -> bool:
    first = val.split()[0] if val.split() else ""
    return bool(BLOCK_SCALAR_RE.match(first))


def iter_env_files(repo: Path) -> Iterator[Path]:
    """Yield committed-tree .env secret files (excluding safe example templates)."""
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = sorted(name for name in dirnames if name not in ENV_PRUNE_DIRS)
        current = Path(dirpath)
        for filename in sorted(filenames):
            lowered = filename.lower()
            if (lowered == ".env" or lowered.startswith(".env.")) and lowered not in SAFE_ENV_TEMPLATES:
                yield current / filename


def _plain_scalar_yaml_error(val: str) -> str | None:
    """Return an error reason if an unquoted YAML scalar contains syntax hazards."""
    if not val:
        return None
    if _is_block_scalar_header(val):
        return "block scalar not allowed"
    if COLON_SPACE_RE.search(val) or val.endswith(":"):
        return "unquoted ': ' in scalar"
    if val[0] in YAML_INDICATORS:
        return f"unquoted scalar starts with YAML indicator '{val[0]}'"
    if val in ("-", "?") or val.startswith(("- ", "? ")):
        return f"unquoted scalar starts with YAML indicator '{val[0]}'"
    return None


def parse_skill_frontmatter(content: str, skill_dir_name: str, rel: Path) -> FrontmatterResult:
    """Validate and extract SKILL.md frontmatter fields."""
    res = FrontmatterResult()
    rel_posix = rel.as_posix()
    lines = content.splitlines()
    if not lines or lines[0] != "---":
        res.errors.append(f"missing frontmatter: {rel_posix}")
        return res

    close_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx] == "---":
            close_idx = idx
            break
    if close_idx is None:
        res.errors.append(f"unterminated frontmatter: {rel_posix}")
        return res

    fields: dict[str, str] = {}
    block_lines = lines[1:close_idx]
    prev_key: str | None = None
    for line in block_lines:
        if not line.strip() or line.lstrip(" \t").startswith("#"):
            continue
        if line[0] in (" ", "\t"):
            if prev_key == "description" and _is_block_scalar_header(fields.get("description", "").strip()):
                continue  # already reported as block-scalar description below
            res.errors.append(f"multiline or indented frontmatter line: {rel_posix}")
            continue
        match = re.match(r"^([A-Za-z0-9_-]+):(?:[ \t]+(.*))?$", line)
        if not match:
            res.errors.append(f"malformed frontmatter line: {rel_posix}")
            prev_key = None
            continue
        key = match.group(1)
        val = match.group(2) if match.group(2) is not None else ""
        if key in fields:
            res.errors.append(f"duplicate frontmatter key '{key}': {rel_posix}")
            prev_key = key
            continue
        fields[key] = val
        prev_key = key

    if "disable_model_invocation" in fields:
        res.errors.append(
            f"typo in frontmatter key 'disable_model_invocation' (use hyphenated disable-model-invocation): {rel_posix}"
        )

    # Validate name
    if "name" not in fields or not fields["name"].strip():
        res.errors.append(f"missing or multiline name: {rel_posix}")
    else:
        name_val, _, name_err = parse_yaml_scalar(fields["name"])
        if name_err or not name_val:
            res.errors.append(f"missing or multiline name: {rel_posix}")
        else:
            res.name = name_val
            if name_val != skill_dir_name:
                res.errors.append(f"frontmatter name mismatch: {rel_posix}: {name_val} != {skill_dir_name}")
            if not NAME_RE.match(name_val):
                res.errors.append(f"invalid skill name: {rel_posix}: {name_val}")

    # Validate description
    if "description" not in fields or not fields["description"].strip():
        res.errors.append(f"missing description: {rel_posix}")
    else:
        raw_desc = fields["description"].strip(" \t")
        desc_val, quoted, desc_err = parse_yaml_scalar(raw_desc)
        if desc_err is not None:
            res.errors.append(f"invalid description scalar ({desc_err}): {rel_posix}")
        elif not quoted and _has_unquoted_comment(raw_desc):
            res.errors.append(
                f"unquoted '#' comment in description (quote the scalar to avoid silent truncation): {rel_posix}"
            )
        elif not desc_val:
            res.errors.append(f"missing description: {rel_posix}")
        elif not quoted and _is_block_scalar_header(desc_val):
            res.errors.append(f"block-scalar description: {rel_posix}")
        elif not quoted and (COLON_SPACE_RE.search(desc_val) or desc_val.endswith(":")):
            # Plain YAML scalars with ': ' or ':\t' parse as nested mappings and cause
            # the skills installer CLI to skip the skill silently.
            res.errors.append(f"unquoted description with ': ' (invalid YAML, skipped by installers): {rel_posix}")
        elif not quoted and (
            desc_val[0] in YAML_INDICATORS
            or desc_val in ("-", "?")
            or desc_val.startswith(("- ", "? "))
        ):
            res.errors.append(f"unquoted description starts with YAML indicator '{desc_val[0]}': {rel_posix}")
        elif "<" in desc_val or ">" in desc_val:
            res.errors.append(f"angle bracket in description: {rel_posix}")
        elif len(desc_val) > DESCRIPTION_LIMIT:
            res.errors.append(f"description too long: {rel_posix}: {len(desc_val)} > {DESCRIPTION_LIMIT} chars")
        else:
            res.description = desc_val

    # Validate disable-model-invocation (strict unquoted boolean true)
    if "disable-model-invocation" in fields:
        marker_val, marker_quoted, marker_err = parse_yaml_scalar(fields["disable-model-invocation"])
        if marker_err or marker_quoted or marker_val != "true":
            res.errors.append(f"disable-model-invocation must be unquoted true when present: {rel_posix}")
            res.manual = None
        else:
            res.manual = True
    else:
        res.manual = False

    # Validate extra frontmatter keys against the Agent Skills allowlist so typos
    # (e.g. disabled-model-invocation, user-invocable) cannot silently disable rules.
    known_keys = {"name", "description", "disable-model-invocation", "disable_model_invocation"}
    for key, raw_val in fields.items():
        if key in known_keys:
            continue
        if key not in ALLOWED_FRONTMATTER_KEYS:
            res.errors.append(f"unknown frontmatter key '{key}': {rel_posix}")
            continue
        val, quoted, err = parse_yaml_scalar(raw_val)
        if err is not None:
            res.errors.append(f"invalid frontmatter scalar for '{key}' ({err}): {rel_posix}")
            continue
        if not quoted and val:
            plain_err = _plain_scalar_yaml_error(val)
            if plain_err is not None:
                res.errors.append(f"invalid frontmatter scalar for '{key}' ({plain_err}): {rel_posix}")

    return res


def parse_openai_yaml_subset(text: str) -> tuple[dict[str, object] | None, str | None]:
    """Parse the flat agents/openai.yaml subset strictly.

    Accepts nested mappings, single-line scalars (unquoted `true`/`false` parsed
    as Python `bool`, all other scalars as `str`), blank lines, and `#` comments.
    Rejects tabs, indented keys under scalars, inconsistent sibling indentation,
    duplicate keys, invalid quoted scalars, block scalars, leading YAML
    indicators, and unquoted ': ' in scalars.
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
        if not quoted and scalar:
            plain_err = _plain_scalar_yaml_error(scalar)
            if plain_err is not None:
                return None, f"line {lineno}: {plain_err}"
            if scalar == "true":
                parent_dict[key] = True
                continue
            if scalar == "false":
                parent_dict[key] = False
                continue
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


def strip_markdown_fences(content: str) -> str:
    """Return Markdown text minus fenced code blocks (preserving inline code)."""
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
            lines.append(line)
        else:
            stripped = line.lstrip(" \t")
            trimmed = stripped.rstrip(" \t")
            if (
                trimmed
                and trimmed[0] == fence_char
                and len(trimmed) >= fence_len
                and set(trimmed) == {fence_char}
            ):
                fence_char = None
                fence_len = 0
    return "\n".join(lines)


def extract_markdown_prose(content: str) -> str:
    """Return Markdown text minus fenced code blocks and inline code spans."""
    return "\n".join(_strip_inline_code(line) for line in strip_markdown_fences(content).splitlines())


def iter_inline_code_spans(content: str) -> Iterator[str]:
    """Yield inline code span contents outside fenced code blocks."""
    for line in strip_markdown_fences(content).splitlines():
        i = 0
        n = len(line)
        while i < n:
            if line[i] != "`":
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
                i = j
            else:
                yield line[j:close]
                i = close + len(ticks)


def _parse_inline_destination(text: str, pos: int) -> tuple[str | None, int]:
    """Parse destination starting immediately after `](` at `pos`.

    Supports `<dest with spaces>`, balanced single-level parentheses such as
    `foo(1).md`, and optional link titles after whitespace.
    """
    n = len(text)
    i = pos
    while i < n and text[i] in (" ", "\t"):
        i += 1
    if i >= n:
        return None, pos
    if text[i] == "<":
        end = text.find(">", i + 1)
        if end == -1 or "\n" in text[i:end]:
            return None, pos
        dest = text[i + 1 : end].strip()
        j = end + 1
        while j < n and text[j] != ")" and text[j] != "\n":
            j += 1
        if j < n and text[j] == ")":
            return dest, j + 1
        return None, pos

    start = i
    depth = 0
    while i < n:
        ch = text[i]
        if ch in (" ", "\t", "\n", "\r"):
            break
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                return text[start:i], i + 1
            depth -= 1
        i += 1
    if i == start:
        return None, pos
    dest = text[start:i]
    # Skip optional title before closing ')'
    j = i
    while j < n and text[j] != ")" and text[j] != "\n":
        j += 1
    if j < n and text[j] == ")":
        return dest, j + 1
    return None, pos


def _paragraph_start(prose: str, close_idx: int) -> int:
    """Return the start offset of the Markdown paragraph containing `close_idx`."""
    nl = prose.rfind("\n", 0, close_idx)
    while nl != -1:
        prev_nl = prose.rfind("\n", 0, nl)
        if not prose[prev_nl + 1 : nl].strip(" \t\r"):
            return nl + 1
        nl = prev_nl
    return 0


def _is_backslash_escaped(text: str, idx: int, floor: int = 0) -> bool:
    """Return True when `text[idx]` is preceded by an odd number of backslashes."""
    bs = 0
    j = idx - 1
    while j >= floor and text[j] == "\\":
        bs += 1
        j -= 1
    return bs % 2 == 1


def _has_matching_open_bracket(prose: str, close_idx: int) -> bool:
    """Return True if `]` at `close_idx` closes a `[` within the same Markdown paragraph."""
    para_start = _paragraph_start(prose, close_idx)
    if _is_backslash_escaped(prose, close_idx, para_start):
        return False
    depth = 0
    k = close_idx - 1
    while k >= para_start:
        ch = prose[k]
        if ch in ("[", "]") and not _is_backslash_escaped(prose, k, para_start):
            if ch == "]":
                depth += 1
            elif depth == 0:
                return True
            else:
                depth -= 1
        k -= 1
    return False


def iter_markdown_link_targets(prose: str) -> Iterator[str]:
    """Yield inline link/image destinations (including nested/multiline links) and reference defs."""
    # Reference-style link definitions: `[id]: target`
    for line in prose.splitlines():
        m = REF_LINK_DEF_RE.match(line)
        if m:
            target = m.group(1) if m.group(1) is not None else m.group(2)
            if target:
                yield target

    # Inline links `[...](...)`, handling nested brackets (`[![alt](img)](doc)`)
    # and multi-line link labels within the same paragraph.
    n = len(prose)
    i = 0
    while i < n:
        idx = prose.find("](", i)
        if idx == -1:
            break
        if _has_matching_open_bracket(prose, idx):
            dest, next_pos = _parse_inline_destination(prose, idx + 2)
            if dest is not None:
                yield dest
                i = next_pos
                continue
        i = idx + 2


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


def check_markdown_links(
    md_path: Path,
    repo: Path,
    content: str,
    *,
    owning_skill: Path | None = None,
    allowed_external_dirs: tuple[Path, ...] = (),
) -> list[str]:
    """Return error strings for broken, backslash, escaping, or non-self-contained links."""
    errors: list[str] = []
    rel = md_path.relative_to(repo).as_posix()
    resolved_repo = repo.resolve()
    resolved_owner = owning_skill.resolve() if owning_skill is not None else None
    resolved_allowed = tuple(p.resolve() for p in allowed_external_dirs)

    for raw_target in iter_markdown_link_targets(extract_markdown_prose(content)):
        local = relative_link_target(raw_target)
        if local is None:
            continue
        if "\\" in local:
            errors.append(f"backslash in relative link (use POSIX '/'): {rel}: {raw_target}")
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
        if resolved_owner is not None:
            in_bounds = False
            for allowed_root in (resolved_owner, *resolved_allowed):
                try:
                    resolved_candidate.relative_to(allowed_root)
                    in_bounds = True
                    break
                except ValueError:
                    continue
            if not in_bounds:
                errors.append(
                    f"relative link escapes skill '{owning_skill.name}' (breaks standalone install): {rel}: {raw_target}"
                )
                continue
        if not path_exists_case_sensitive(resolved_repo, candidate):
            errors.append(f"missing relative link: {rel}: {raw_target}")
    return errors


def check_backticked_skill_paths(
    md_path: Path,
    repo: Path,
    content: str,
    *,
    owning_skill: Path,
    allowed_external_dirs: tuple[Path, ...] = (),
) -> list[str]:
    """Validate unlinked backticked local asset paths inside a published skill's Markdown."""
    errors: list[str] = []
    rel = md_path.relative_to(repo).as_posix()
    resolved_repo = repo.resolve()
    resolved_owner = owning_skill.resolve()
    resolved_allowed = tuple(p.resolve() for p in allowed_external_dirs)
    seen: set[str] = set()

    for span in iter_inline_code_spans(content):
        for raw_token in span.split():
            token = raw_token.lstrip("([{'\"").rstrip(".,;:()[]{}'\"")
            if not token or token in seen or token.endswith("/"):
                continue
            if any(ch in token for ch in "<>*{}$"):
                continue
            if not BACKTICK_ASSET_RE.match(token):
                continue
            seen.add(token)

            candidate = (resolved_repo / md_path.relative_to(repo)).parent / token
            if (
                not token.startswith("../")
                and md_path.parent.resolve() != resolved_owner
                and not path_exists_case_sensitive(resolved_repo, candidate)
            ):
                skill_root_candidate = resolved_owner / token
                if path_exists_case_sensitive(resolved_repo, skill_root_candidate):
                    candidate = skill_root_candidate

            try:
                resolved_candidate = candidate.resolve()
            except OSError:
                errors.append(f"missing backticked asset path: {rel}: `{token}`")
                continue
            try:
                resolved_candidate.relative_to(resolved_repo)
            except ValueError:
                errors.append(f"backticked asset path escapes repo: {rel}: `{token}`")
                continue

            in_bounds = False
            for allowed_root in (resolved_owner, *resolved_allowed):
                try:
                    resolved_candidate.relative_to(allowed_root)
                    in_bounds = True
                    break
                except ValueError:
                    continue
            if not in_bounds:
                errors.append(
                    f"backticked asset path escapes skill '{owning_skill.name}' (breaks standalone install): {rel}: `{token}`"
                )
                continue
            if not path_exists_case_sensitive(resolved_repo, candidate):
                errors.append(f"missing backticked asset path: {rel}: `{token}`")
    return errors


def _python_imported_names(text: str) -> set[str]:
    names: set[str] = set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return names
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.update(alias.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                names.update(node.module.split("."))
            for alias in node.names:
                names.add(alias.name)
    return names


def find_orphan_skill_assets(
    skill_dir: Path,
    repo: Path,
    *,
    consumer_skills: tuple[Path, ...] = (),
) -> list[str]:
    """Return error strings for shipped skill assets unreachable from SKILL.md (or allowlisted consumers)."""
    assets: list[Path] = []
    for sub in ASSET_SUBDIRS:
        sub_dir = skill_dir / sub
        if sub_dir.is_dir():
            for path in iter_public_files(sub_dir):
                if path.name == "__init__.py":
                    continue
                assets.append(path)
    if not assets:
        return []

    queue: list[Path] = [skill_dir / "SKILL.md"]
    for consumer in consumer_skills:
        for path in iter_public_files(consumer):
            if "tests" not in path.relative_to(consumer).parts:
                queue.append(path)

    visited: set[Path] = set()
    reached: set[Path] = set()
    while queue:
        current = queue.pop()
        if current in visited or not current.is_file():
            continue
        visited.add(current)
        text = read_utf8_optional(current)
        if text is None:
            continue
        imported = _python_imported_names(text) if current.suffix.lower() == ".py" else set()
        for asset in assets:
            if asset in reached:
                continue
            rel_skill = asset.relative_to(skill_dir).as_posix()
            if rel_skill in text or asset.name in text or (
                asset.suffix.lower() == ".py" and asset.stem in imported
            ):
                reached.add(asset)
                queue.append(asset)

    return [
        f"unreferenced skill asset (orphan): {asset.relative_to(repo).as_posix()}"
        for asset in sorted(assets)
        if asset not in reached
    ]
