from __future__ import annotations

import json
import os
import re
from pathlib import Path

from skills_doctor.probes import PROBES

NAME = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
SKIP_DIRS = frozenset({".git", ".local", ".scratch", ".venv", "venv", "node_modules", "__pycache__"})
KNOWN_TOOLS = frozenset({
    "python3", "python", "bash", "git", "gh", "glab", "lark-cli", "aws",
    "kubectl", "argocd", "kargo", "terraform", "docker", "ssh", "node",
    "npm", "npx", "uv", "just", "jq", "curl", "agent-browser", "orca",
})
CAPABILITY_KEYS = frozenset({"tools", "permission", "owner", "remediation", "probe", "approval", "runtime"})
SKILL_REQUIRED_KEYS = frozenset({"sources", "profiles"})
SKILL_ALLOWED_KEYS = SKILL_REQUIRED_KEYS | frozenset({"ignored_tool_hints"})


class CatalogError(ValueError):
    pass


def discover_skills(root: Path, directories: list[str] | None = None) -> dict[str, Path]:
    resolved_root = root.resolve()
    if not directories:
        directories = next(
            ([d] for d in (".claude/skills", ".agents/skills", ".codex/skills") if (resolved_root / d).is_dir()),
            ["."],
        )
    found: dict[str, Path] = {}
    for directory in directories:
        base = (resolved_root / directory).resolve()
        if not base.is_relative_to(resolved_root) or not base.is_dir():
            raise CatalogError("Skill directory must exist inside the selected repository")
        for current, children, files in os.walk(base, followlinks=False):
            children[:] = sorted(
                d for d in children if d not in SKIP_DIRS and not (Path(current) / d).is_symlink()
            )
            if "SKILL.md" not in files:
                continue
            entry = Path(current) / "SKILL.md"
            children[:] = []
            if entry.is_symlink():
                continue
            name = entry.parent.name
            if not NAME.fullmatch(name):
                raise CatalogError("Invalid discovered skill directory name")
            if name in found and found[name] != entry.parent:
                raise CatalogError(f"Duplicate skill name; narrow --skills-dir: {name}")
            found[name] = entry.parent
    if not found:
        raise CatalogError("No skills found in the selected directories")
    return dict(sorted(found.items()))


def unreviewed_catalog(root: Path, discovered: dict[str, Path]) -> dict:
    resolved_root = root.resolve()
    return {
        "version": 1,
        "capabilities": {
            "unreviewed": {
                "tools": [], "permission": "Requirements have not been curated for this skill.",
                "owner": "Skill owner / intended operator",
                "remediation": "Read the skill and its references; declare required tools, roles and runtime dependencies in a target-local catalog.",
                "probe": "manual", "approval": "Inventory authorizes no business action.", "runtime": [],
            },
        },
        "skills": {
            name: {
                "sources": [(path.resolve() / "SKILL.md").relative_to(resolved_root).as_posix()],
                "profiles": {"unreviewed": ["unreviewed"]},
            }
            for name, path in discovered.items()
        },
    }


def load_catalog(root: Path, path: Path, discovered: dict[str, Path]) -> dict:
    resolved_root = root.resolve()
    if not path.resolve().is_relative_to(resolved_root):
        raise CatalogError("Catalog must stay inside the selected repository")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise CatalogError(f"Invalid catalog ({type(error).__name__})") from None

    if not isinstance(data, dict) or set(data) != {"version", "capabilities", "skills"} or (
        type(data["version"]) is not int or data["version"] != 1
    ):
        raise CatalogError("Unsupported catalog schema")
    capabilities, skills = data["capabilities"], data["skills"]
    if not isinstance(capabilities, dict) or not isinstance(skills, dict):
        raise CatalogError("Capabilities and skills must be objects")

    for name, spec in capabilities.items():
        if not isinstance(name, str) or not isinstance(spec, dict) or (
            not NAME.fullmatch(name) or set(spec) != CAPABILITY_KEYS
        ):
            raise CatalogError(f"Invalid capability: {name}")
        if not isinstance(spec["tools"], list) or any(
            not isinstance(tool, str) or not NAME.fullmatch(tool)
            for tool in spec["tools"]
        ):
            raise CatalogError(f"Invalid tool declaration: {name}")
        if not isinstance(spec["probe"], str) or spec["probe"] not in PROBES:
            raise CatalogError(f"Unknown probe: {name}")
        if not isinstance(spec["runtime"], list) or any(
            not isinstance(item, str) or not item.strip() for item in spec["runtime"]
        ):
            raise CatalogError(f"Invalid runtime requirements: {name}")
        for field in ("permission", "owner", "remediation", "approval"):
            if not isinstance(spec[field], str) or not spec[field].strip():
                raise CatalogError(f"Missing {field}: {name}")

    missing, stale = discovered.keys() - skills.keys(), skills.keys() - discovered.keys()
    if missing or stale:
        raise CatalogError(
            f"Catalog coverage mismatch; missing={sorted(missing)}, stale={sorted(stale)}"
        )

    for name, spec in skills.items():
        if (
            not isinstance(spec, dict)
            or not (SKILL_REQUIRED_KEYS <= set(spec) <= SKILL_ALLOWED_KEYS)
            or not isinstance(spec["profiles"], dict)
            or not spec["profiles"]
        ):
            raise CatalogError(f"Invalid skill declaration: {name}")
        if "ignored_tool_hints" in spec:
            ignored = spec["ignored_tool_hints"]
            if not isinstance(ignored, list) or any(
                not isinstance(tool, str) or not NAME.fullmatch(tool) for tool in ignored
            ):
                raise CatalogError(f"Invalid ignored_tool_hints: {name}")
        if not isinstance(spec["sources"], list) or not spec["sources"]:
            raise CatalogError(f"Missing evidence sources: {name}")
        entrypoint = (discovered[name].resolve() / "SKILL.md").relative_to(resolved_root).as_posix()
        if entrypoint not in spec["sources"]:
            raise CatalogError(f"Skill entrypoint missing from evidence: {name}")
        for source in spec["sources"]:
            if not isinstance(source, str) or not source.strip() or "\0" in source:
                raise CatalogError(f"Invalid evidence source: {name}")
            src_path = Path(source)
            if (
                "\\" in source
                or source.startswith("/")
                or re.match(r"^[A-Za-z]:", source)
                or src_path.is_absolute()
                or ".." in src_path.parts
            ):
                raise CatalogError(f"Evidence source must be a relative path inside the repository: {name}")
            try:
                resolved = (resolved_root / src_path).resolve()
            except (OSError, ValueError) as exc:
                raise CatalogError(f"Invalid evidence source: {name}") from exc
            if not resolved.is_relative_to(resolved_root) or not resolved.is_file():
                raise CatalogError(f"Missing or external evidence source: {name}")
            if resolved.suffix.lower() != ".md":
                raise CatalogError(f"Evidence must be Markdown documentation: {name}")
        for profile, requirements in spec["profiles"].items():
            if not isinstance(profile, str) or not NAME.fullmatch(profile) or not isinstance(requirements, list) or not requirements:
                raise CatalogError(f"Invalid profile: {name}")
            for requirement in requirements:
                alternatives = requirement if isinstance(requirement, list) else [requirement]
                if not alternatives or any(
                    not isinstance(item, str) or item not in capabilities
                    for item in alternatives
                ):
                    raise CatalogError(f"Unknown capability in {name}/{profile}")
    return data


def _iter_inline_code_spans(line: str) -> list[str]:
    """Extract Markdown inline code span contents from a single line."""
    spans: list[str] = []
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
            spans.append(line[j:close])
            i = close + len(ticks)
    return spans


def tool_mentions(root: Path, skill_dir: Path, tools: set[str] | frozenset[str]) -> dict[str, list[str]]:
    """Collect hints from Markdown inline code spans, not plain prose between spans."""
    resolved_root = root.resolve()
    resolved_skill = skill_dir.resolve()
    found: dict[str, list[str]] = {}
    patterns = {
        tool: re.compile(r"(?<![\w-])" + re.escape(tool) + r"(?![\w-])")
        for tool in tools
    }
    md_files: list[Path] = []
    for current, children, files in os.walk(resolved_skill, followlinks=False):
        children[:] = sorted(
            d for d in children if d not in SKIP_DIRS and not (Path(current) / d).is_symlink()
        )
        for filename in sorted(files):
            if filename.lower().endswith(".md"):
                md_files.append(Path(current) / filename)

    for source in md_files:
        if source.is_symlink() or not source.resolve().is_relative_to(resolved_root):
            continue
        if source.stat().st_size > 512_000:
            continue
        rel_posix = source.resolve().relative_to(resolved_root).as_posix()
        for number, line in enumerate(source.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            spans = _iter_inline_code_spans(line)
            if not spans:
                continue
            for tool, pattern in patterns.items():
                if len(found.get(tool, ())) >= 3:
                    continue
                if any(pattern.search(span) for span in spans):
                    found.setdefault(tool, []).append(f"{rel_posix}:{number}")
    return found
