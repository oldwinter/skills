"""Shared runtime primitives for the maintenance-loop suite (`loop-*`).

Single source of truth for atomic UTF-8/LF file I/O, `.loop/config.json`
discovery and schema defaults, `stateDir` resolution, and safe identifier
validation. Imported by `lockfile.py`, `desk.py`, `loopkit.py`, and sibling
`../loop-triage-github/scripts/watch-prs.py` (permitted by ADR-001).

Standard library only; Windows and POSIX.
"""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from pathlib import Path

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_STATE = 3

DEFAULT_TRUSTED_LOGINS: tuple[str, ...] = ("coderabbitai[bot]",)
REPO_NAME_RE = re.compile(r"^(?!\.\.?/)[A-Za-z0-9_.-]+/(?!\.\.?$)[A-Za-z0-9_.-]+$")

LOOP_DEFAULTS: dict[str, dict] = {
    "triage-github": {"interval": "30m", "enabled": True},
    "watch-social": {"interval": "60m", "enabled": False, "sources": ["x", "discord", "reddit"]},
    "nightly-review": {"interval": "24h", "enabled": True},
}

CONFIG_TEMPLATE: dict = {
    "version": 1,
    "project": None,
    "repo": None,
    "defaultBranch": None,
    "stateDir": None,
    "lessonsPath": "LESSONS.md",
    "rulesPath": ".agents/rules/acceptance.md",
    "agentsPath": "AGENTS.md",
    "verifyDoc": None,
    "worktreeCmd": None,
    "checks": [],
    "trustedLogins": list(DEFAULT_TRUSTED_LOGINS),
    "windowDays": 3,
    "desk": {"kind": "files"},
    "loops": {},
}


class LoopFileError(RuntimeError):
    """A config or state file exists but cannot be read or parsed."""


class LoopUsageError(Exception):
    """Bad arguments or unusable configuration (exit code 2)."""


def default_state_dir(project: str) -> str:
    return f"~/.local/state/{project}-loops"


def expand_state_dir(value: str, base_dir: Path | None = None) -> Path:
    """Expand ``~`` and resolve relative paths against ``base_dir`` (repo root) when given."""
    raw = Path(os.path.expanduser(str(value)))
    if not raw.is_absolute() and base_dir is not None:
        return (Path(base_dir) / raw).resolve()
    return raw


def write_text(path: Path, text: str) -> None:
    """Write UTF-8 LF text atomically via a unique sibling temp file + fsync + os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=str(path.parent),
        prefix=path.name + ".",
        suffix=".tmp",
        delete=False,
        newline="\n",
    )
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, path)
    except BaseException:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise


def write_json(path: Path, payload: object) -> None:
    """Write JSON atomically with LF endings."""
    write_text(path, json.dumps(payload, indent=2, sort_keys=True) + "\n")


def read_text_strict(path: Path) -> str:
    """Read a UTF-8/UTF-8-BOM text file, raising LoopFileError on I/O or decode failure."""
    try:
        return Path(path).expanduser().read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise LoopFileError(f"{path}: {exc}") from exc


def read_json_optional(path: Path, default: object = None) -> object:
    """Read JSON using utf-8-sig; return ``default`` when missing, unreadable, or corrupt."""
    try:
        with Path(path).open(encoding="utf-8-sig") as handle:
            return json.load(handle)
    except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
        return default


def read_json_strict(path: Path, default: object = None) -> object:
    """Read JSON using utf-8-sig; missing returns ``default``, corrupt/unreadable raises LoopFileError."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return default
    except (OSError, UnicodeError) as exc:
        raise LoopFileError(f"{path}: {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise LoopFileError(f"{path}: unreadable JSON ({exc})") from exc


def sanitize_filename_token(raw: str, label: str = "id") -> str:
    """Sanitize a card or lock identifier into a non-empty, non-traversal filename token."""
    text = str(raw).strip()
    if not text:
        raise LoopUsageError(f"{label} is empty")
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in text)
    if not safe or safe in (".", "..") or set(safe) <= {"-", "."}:
        raise LoopUsageError(f"{label} {raw!r} is not a valid identifier")
    return safe


def config_path(repo_root: Path) -> Path:
    return Path(repo_root) / ".loop" / "config.json"


def find_config(start: Path, *, walk_parents: bool = False) -> tuple[Path, dict] | None:
    """Locate and strictly parse ``.loop/config.json``.

    Raises ``LoopFileError`` if a config file exists at the inspected location
    but is unreadable, invalid JSON, or not a JSON object (never silently falls
    back to a weaker default or a parent directory's config).
    """
    start_resolved = Path(start).resolve()
    candidates = (start_resolved, *start_resolved.parents) if walk_parents else (start_resolved,)
    for base in candidates:
        cfg_file = config_path(base)
        if not cfg_file.is_file():
            continue
        data = read_json_strict(cfg_file, None)
        if not isinstance(data, dict):
            raise LoopFileError(f"{cfg_file}: expected a JSON object")
        return base, data
    return None


def resolve_state_dir(
    explicit: str | None,
    repo_root: Path,
    *,
    walk_parents: bool = False,
) -> Path | None:
    """Canonical precedence: ``--state`` > ``.loop/config.json`` ``stateDir`` > ``$LOOP_STATE``.

    Relative ``stateDir`` values in ``.loop/config.json`` resolve relative to
    the config's repository root rather than ``Path.cwd()``.
    Raises ``LoopFileError`` if an existing ``.loop/config.json`` is corrupt.
    """
    if explicit:
        return expand_state_dir(explicit)
    found = find_config(repo_root, walk_parents=walk_parents)
    if found is not None:
        cfg_root, data = found
        raw_state = data.get("stateDir")
        if raw_state:
            return expand_state_dir(str(raw_state), base_dir=cfg_root)
    env = os.environ.get("LOOP_STATE")
    if env:
        return expand_state_dir(env)
    return None


def apply_config_defaults(config: dict) -> dict:
    """Return a copy of ``config`` with all schema defaults populated while keeping unknown keys."""
    merged = copy.deepcopy(CONFIG_TEMPLATE)
    merged["loops"] = {name: copy.deepcopy(values) for name, values in LOOP_DEFAULTS.items()}
    for key, value in config.items():
        merged[key] = copy.deepcopy(value)
    existing_loops = config.get("loops")
    if isinstance(existing_loops, dict):
        loops = {name: copy.deepcopy(values) for name, values in LOOP_DEFAULTS.items()}
        for name, values in existing_loops.items():
            if isinstance(values, dict) and isinstance(loops.get(name), dict):
                loops[name].update(copy.deepcopy(values))
            else:
                loops[name] = copy.deepcopy(values)
        merged["loops"] = loops
    if not merged.get("lessonsPath"):
        merged["lessonsPath"] = CONFIG_TEMPLATE["lessonsPath"]
    if not merged.get("rulesPath"):
        merged["rulesPath"] = CONFIG_TEMPLATE["rulesPath"]
    if not merged.get("agentsPath"):
        merged["agentsPath"] = CONFIG_TEMPLATE["agentsPath"]
    if not isinstance(merged.get("desk"), dict) or not merged["desk"].get("kind"):
        merged["desk"] = {"kind": "files"}
    if not isinstance(merged.get("checks"), list):
        merged["checks"] = []
    if not isinstance(merged.get("trustedLogins"), list):
        merged["trustedLogins"] = list(DEFAULT_TRUSTED_LOGINS)
    try:
        window = int(merged.get("windowDays") or 3)
        merged["windowDays"] = window if window >= 1 else 3
    except (TypeError, ValueError):
        merged["windowDays"] = 3
    try:
        merged["version"] = int(merged.get("version") or 1)
    except (TypeError, ValueError):
        merged["version"] = 1
    return merged
