"""Shared constants, exceptions, formatting, statistics, metrics, and path scope rules."""

from __future__ import annotations

import datetime as dt
import math
import os
import re
import statistics
from pathlib import Path
from typing import Any, Dict, List, Optional

SESSION = ".autoresearch"
SCHEMA = 1
METRIC_RE = re.compile(r"^\s*METRIC\s+([A-Za-z0-9_.\-µ]+)\s*=\s*(\S+)\s*$")
FAILED = ("crash", "timeout", "checks_failed")
COUNT_ORDER = ("keep", "undone", "discard", "crash", "timeout", "checks_failed")
TAIL_LINES = 25
HOOK_TIMEOUT = 30
HOOK_OUTPUT_LIMIT = 4096
NOISE_PROBE_SECONDS = 20.0
RECENT = 8
SCRIPTS_DIR = Path(__file__).resolve().parent.parent
SCRIPT = SCRIPTS_DIR / "autoresearch.py"
SKILL_DIR = SCRIPTS_DIR.parent

PRESETS: Dict[str, Dict[str, Any]] = {
    "claude": {"argv": ["claude", "-p", "--dangerously-skip-permissions"], "model": ["--model"]},
    "codex": {
        "argv": ["codex", "exec", "--dangerously-bypass-approvals-and-sandbox"],
        "model": ["-m"],
        "tail": ["-"],
    },
    "pi": {"argv": ["pi", "-p"], "model": ["--model"]},
}


class ARError(Exception):
    """A user-facing error: printed without a traceback."""

    code = 2


class Halt(ARError):
    """The session is not active, so no experiment may run."""

    code = 3


class LockContentionError(ARError):
    """Another controller command currently holds the session lock."""


def ar_hint(rel_launcher: str) -> str:
    """Platform-appropriate invocation hint for the session launcher."""
    return f"sh {rel_launcher}" if os.name == "nt" else rel_launcher


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def from_iso(text: str) -> dt.datetime:
    cleaned = text.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(cleaned)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def fmt(value: Optional[float]) -> str:
    if value is None:
        return "-"
    if float(value).is_integer() and abs(value) < 1e15:
        return f"{int(value):,}"
    magnitude = abs(value)
    if magnitude >= 1000:
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    if magnitude >= 1:
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return f"{value:.6g}"


def fmt_cli_number(value: float) -> str:
    """Format a float for CLI flags (never inserts thousands commas)."""
    if float(value).is_integer() and abs(value) < 1e15:
        return str(int(value))
    return f"{value:.6g}"


def pct(new: Optional[float], ref: Optional[float]) -> str:
    if new is None or ref is None or ref == 0:
        return "n/a"
    return f"{(new - ref) / abs(ref) * 100:+.2f}%"


def slug(text: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return value[:40].strip("-") or "run"


def short(sha: Optional[str]) -> str:
    return sha[:7] if sha else "-"


def minutes_left(deadline: Optional[str]) -> Optional[float]:
    if not deadline:
        return None
    return (from_iso(deadline) - utcnow()).total_seconds() / 60


def median(values: List[float]) -> float:
    return float(statistics.median(values))


def mad(values: List[float]) -> float:
    center = median(values)
    return median([abs(v - center) for v in values])


def tail(text: str, lines: int = TAIL_LINES) -> str:
    rows = text.rstrip().splitlines()
    return "\n".join(rows[-lines:])


def to_number(text: str) -> Optional[float]:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def reached(value: float, target: float, direction: str) -> bool:
    return value <= target if direction == "lower" else value >= target


def gain(value: float, best: float, direction: str) -> float:
    """Positive when `value` is better than `best`."""
    return best - value if direction == "lower" else value - best


def threshold(config: Dict[str, Any], best: float) -> float:
    limit = float(config.get("min_delta") or 0)
    if config.get("min_rel"):
        limit = max(limit, abs(best) * float(config["min_rel"]))
    return limit


def decide(value: float, best: float, config: Dict[str, Any], simplification: bool) -> str:
    delta = gain(value, best, config["metric"]["direction"])
    limit = threshold(config, best)
    if delta > limit:
        return "improved"
    if simplification and delta >= -limit:
        return "simplification"
    return "worse"


def parse_asi(pairs: Optional[List[str]]) -> Dict[str, str]:
    asi: Dict[str, str] = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise ARError(f"--asi expects key=value, got {pair!r}")
        key, value = pair.split("=", 1)
        asi[key.strip()] = value.strip()
    return asi


def require_positive(value: Optional[float], flag: str) -> None:
    if value is None:
        return
    if not math.isfinite(value) or value <= 0:
        raise ARError(f"{flag} must be a positive finite number, got {value}")


def require_non_negative(value: Optional[float], flag: str) -> None:
    if value is None:
        return
    if not math.isfinite(value) or value < 0:
        raise ARError(f"{flag} must be a non-negative finite number, got {value}")


def require_finite(value: Optional[float], flag: str) -> None:
    if value is None:
        return
    if not math.isfinite(value):
        raise ARError(f"{flag} must be finite, got {value}")


def norm_path(repo: Path, raw: str) -> str:
    """Normalize a scope/protect path relative to repo, collapsing `.` and `..` safely."""
    value = raw.strip().replace("\\", "/")
    if not value:
        raise ARError("scope and protect paths cannot be empty")
    if any(char in value for char in "*?["):
        raise ARError(f"{raw!r}: give files or directories, not globs")
    resolved_repo = repo.resolve()
    candidate = Path(value)
    resolved = candidate.resolve() if candidate.is_absolute() else (resolved_repo / candidate).resolve()
    try:
        rel = resolved.relative_to(resolved_repo).as_posix()
    except ValueError:
        raise ARError(f"{raw!r} is outside the repository {repo}") from None
    rel = rel.rstrip("/") or "."
    if rel == SESSION or rel.startswith(SESSION + "/"):
        raise ARError(f"{raw!r}: the session directory is managed by the controller")
    return rel


def within(path: str, prefixes: List[str]) -> bool:
    return any(prefix == "." or path == prefix or path.startswith(prefix + "/") for prefix in prefixes)
