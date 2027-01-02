#!/usr/bin/env python3
"""Print Obsidian vaults as `source<TAB>path`: every folder that contains a .obsidian directory.

OBSIDIAN_VAULT_ROOT, when it names a vault, is printed alone as `env`. Otherwise, best first:
open (open in Obsidian now), recent (opened before, newest first), found (a shallow search of the
home folder, run only when Obsidian lists no vault). Standard library only.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path

SKIP = frozenset({"Library", "AppData", "node_modules", "Applications", "Music", "Movies", "Pictures"})
DEPTH = 4


def _safe_is_vault(path: Path) -> bool:
    try:
        return (path / ".obsidian").is_dir()
    except (OSError, ValueError):
        return False


def _safe_resolve(path: Path) -> Path | None:
    try:
        return path.resolve()
    except (OSError, ValueError):
        return None


def _safe_expanduser(raw: str) -> Path | None:
    if "\0" in raw:
        return None
    try:
        return Path(raw).expanduser()
    except (OSError, ValueError, RuntimeError):
        return None


def _coerce_ts(raw: object) -> float:
    if isinstance(raw, bool):
        return 0.0
    try:
        val = float(raw or 0)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    return val if math.isfinite(val) else 0.0


def registries(home: Path | None = None, env: Mapping[str, str] | None = None) -> list[Path]:
    """Obsidian's own vault list on macOS, Windows, Linux, Flatpak, and Snap."""
    base_home = home if home is not None else Path.home()
    environ = env if env is not None else os.environ
    appdata_raw = (environ.get("APPDATA") or "").strip()
    config_raw = (environ.get("XDG_CONFIG_HOME") or "").strip()
    appdata = Path(appdata_raw) if appdata_raw else (base_home / "AppData" / "Roaming")
    config = Path(config_raw) if config_raw else (base_home / ".config")
    return [
        base_home / "Library" / "Application Support" / "obsidian" / "obsidian.json",
        appdata / "obsidian" / "obsidian.json",
        config / "obsidian" / "obsidian.json",
        base_home / ".var" / "app" / "md.obsidian.Obsidian" / "config" / "obsidian" / "obsidian.json",
        base_home / "snap" / "obsidian" / "current" / ".config" / "obsidian" / "obsidian.json",
    ]


def registered(
    home: Path | None = None, env: Mapping[str, str] | None = None
) -> list[tuple[str, Path]]:
    """Collect and sort vaults across all Obsidian registries (open first, then newest ts)."""
    entries: list[tuple[bool, float, Path]] = []
    for registry in registries(home=home, env=env):
        try:
            payload = json.loads(registry.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        vaults = payload.get("vaults")
        if not isinstance(vaults, dict):
            continue
        for vault in vaults.values():
            if not isinstance(vault, dict):
                continue
            raw_path = vault.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                continue
            expanded = _safe_expanduser(raw_path)
            if expanded is None:
                continue
            entries.append((bool(vault.get("open")), _coerce_ts(vault.get("ts")), expanded))

    entries.sort(key=lambda item: (not item[0], -item[1], str(item[2])))
    return [("open" if is_open else "recent", path) for is_open, _, path in entries]


def searched(home: Path | None = None) -> Iterator[tuple[str, Path]]:
    """Shallow fallback search of iCloud Obsidian folder and user home."""
    base_home = home if home is not None else Path.home()
    icloud = base_home / "Library" / "Mobile Documents" / "iCloud~md~obsidian" / "Documents"
    try:
        if icloud.is_dir():
            for child in sorted(icloud.iterdir()):
                yield "found", child
    except OSError:
        pass
    # Check top-level symlinks directly under home (without recursing to avoid symlink cycles).
    try:
        for child in sorted(base_home.iterdir()):
            if child.name.startswith(".") or child.name in SKIP:
                continue
            if child.is_symlink() and _safe_is_vault(child):
                yield "found", child
    except OSError:
        pass
    for root, dirs, _ in os.walk(base_home):
        here = Path(root)
        if _safe_is_vault(here):
            yield "found", here
            dirs.clear()
            continue
        depth = len(here.relative_to(base_home).parts)
        dirs[:] = (
            []
            if depth >= DEPTH
            else sorted(d for d in dirs if not d.startswith(".") and d not in SKIP)
        )


def discover_vaults(
    *, home: Path | None = None, env: Mapping[str, str] | None = None
) -> list[tuple[str, Path]]:
    """Return deduplicated `(source, resolved_path)` pairs in priority order."""
    environ = env if env is not None else os.environ
    env_raw = (environ.get("OBSIDIAN_VAULT_ROOT") or "").strip()
    if env_raw:
        env_path = _safe_expanduser(env_raw)
        resolved = _safe_resolve(env_path) if env_path is not None else None
        if resolved is not None and _safe_is_vault(resolved):
            return [("env", resolved)]

    candidates = registered(home=home, env=environ)
    if not any(_safe_is_vault(path) for _, path in candidates):
        candidates = list(searched(home=home))

    found: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    for source, path in candidates:
        resolved = _safe_resolve(path)
        if resolved is None or resolved in seen or not _safe_is_vault(resolved):
            continue
        seen.add(resolved)
        found.append((source, resolved))
    return found


def main(
    argv: list[str] | None = None,
    *,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="Find Obsidian vaults containing a .obsidian directory.")
    parser.parse_args([] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    results = discover_vaults(home=home, env=env)
    if not results:
        print(
            "no folder with a .obsidian directory found; ask the user for the vault path",
            file=sys.stderr,
        )
        return 1
    for source, path in results:
        print(f"{source}\t{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
