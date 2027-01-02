#!/usr/bin/env python3
"""loop-kit runtime: init, doctor, status, config and the tick lock.

``init`` writes ``<repo>/.loop/config.json``, the state directory, the
``LESSONS.md`` and acceptance-rules templates, and its own marked block in
``AGENTS.md``. It is idempotent: an existing config keeps every key it has,
including keys this tool does not know, and an existing ``LESSONS.md`` or rules
file is never overwritten.

Standard library only; Windows and POSIX.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import lockfile  # noqa: E402
import loop_common  # noqa: E402

EXIT_OK = loop_common.EXIT_OK
EXIT_FAIL = loop_common.EXIT_FAIL
EXIT_USAGE = loop_common.EXIT_USAGE
EXIT_STATE = loop_common.EXIT_STATE

SKILL_ROOT = Path(__file__).resolve().parents[1]
SUITE_ROOT = SKILL_ROOT.parent
TEMPLATES_DIR = SKILL_ROOT / "templates"
BLOCK_BEGIN = "<!-- loop-kit:begin -->"
BLOCK_END = "<!-- loop-kit:end -->"

LOOP_SKILL_DIRS = {
    "triage-github": "loop-triage-github",
    "watch-social": "loop-watch-social",
    "nightly-review": "loop-nightly-review",
}
LOOP_DEFAULTS = loop_common.LOOP_DEFAULTS
CONFIG_TEMPLATE = loop_common.CONFIG_TEMPLATE
SEND_CHECK_CRON = "4-59/5 * * * *"

TEMPLATE_FILES = {
    "lessonsPath": "LESSONS.md",
    "rulesPath": "acceptance.md",
}

UsageError = loop_common.LoopUsageError
default_state_dir = loop_common.default_state_dir
expand_state_dir = loop_common.expand_state_dir
config_path = loop_common.config_path


# --------------------------------------------------------------------------
# repository facts
# --------------------------------------------------------------------------


def git(args: list[str], repo_root: Path) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return subprocess.CompletedProcess(["git", *args], 1, "", str(error))


def remote_repo(repo_root: Path) -> str | None:
    result = git(["remote", "get-url", "origin"], repo_root)
    if result.returncode != 0:
        return None
    return parse_remote(result.stdout.strip())


def parse_remote(url: str) -> str | None:
    """``owner/name`` from an https, ssh or scp-style remote URL."""
    if not url:
        return None
    text = url.strip().rstrip("/")
    if re.match(r"^[A-Za-z]:", text):
        return None  # Windows drive path (absolute or drive-relative), not an scp remote
    if text.startswith(("/", "./", "../", "~")) or any(ch in text for ch in ("?", "#", "\\")):
        return None  # local path, query/fragment, or backslash path
    if text.endswith(".git"):
        text = text[: -len(".git")].rstrip("/")
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", text):
        parts = [part for part in text.split("://", 1)[1].split("/") if part]
        if len(parts) < 3 or any(part in (".", "..") for part in parts[1:]):
            return None
        candidate = f"{parts[-2]}/{parts[-1]}"
    else:
        scp = re.match(r"^([^/:\s]+):(.*)$", text)
        if scp:
            parts = [part for part in scp.group(2).split("/") if part]
            if len(parts) < 2 or any(part in (".", "..") for part in parts):
                return None
            candidate = f"{parts[-2]}/{parts[-1]}"
        else:
            candidate = text
    return candidate if loop_common.REPO_NAME_RE.fullmatch(candidate) else None


def current_branch(repo_root: Path) -> str | None:
    result = git(["symbolic-ref", "--quiet", "--short", "HEAD"], repo_root)
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    return None


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------


def load_config(repo_root: Path) -> dict | None:
    payload = lockfile.read_json(config_path(repo_root))
    return payload if isinstance(payload, dict) else None


def _reconfigure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _resolve_repo_file(repo_root: Path, raw_path: object, label: str) -> Path:
    """Resolve a repo-relative file path and refuse any path escaping repo_root."""
    if not isinstance(raw_path, str):
        raise UsageError(f"{label} must be a string path, got {type(raw_path).__name__}")
    text = raw_path.strip()
    if not text:
        raise UsageError(f"{label} cannot be empty")
    if "\0" in text:
        raise UsageError(f"{label} cannot contain NUL bytes")
    if Path(text).is_absolute() or text.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", text):
        raise UsageError(f"{label} {text!r} must be a relative path inside {repo_root}")
    root_resolved = Path(repo_root).resolve()
    try:
        target = (root_resolved / text).resolve()
    except (OSError, ValueError) as error:
        raise UsageError(f"{label} {text!r} is not a valid path: {error}") from error
    if not _is_inside(target, root_resolved) or target == root_resolved:
        raise UsageError(f"{label} {text!r} must stay inside repository {root_resolved}")
    return target


def build_config(existing: dict | None, args: argparse.Namespace, repo_root: Path) -> dict:
    config = loop_common.apply_config_defaults(existing or {})

    detected = remote_repo(repo_root)
    if args.repo:
        cleaned_repo = str(args.repo).strip()
        if not loop_common.REPO_NAME_RE.fullmatch(cleaned_repo):
            raise UsageError(f"invalid --repo {args.repo!r}: expected owner/name")
        config["repo"] = cleaned_repo
    elif not config.get("repo"):
        config["repo"] = detected
    if args.project:
        config["project"] = args.project
    elif not config.get("project"):
        if config.get("repo"):
            config["project"] = str(config["repo"]).split("/")[-1]
        else:
            config["project"] = Path(repo_root).resolve().name
    if args.state_dir:
        config["stateDir"] = args.state_dir
    elif not config.get("stateDir"):
        config["stateDir"] = default_state_dir(str(config["project"]))
    if args.default_branch:
        config["defaultBranch"] = args.default_branch
    elif not config.get("defaultBranch"):
        config["defaultBranch"] = current_branch(repo_root) or "main"
    for flag, key in (
        ("lessons", "lessonsPath"),
        ("rules", "rulesPath"),
        ("agents", "agentsPath"),
    ):
        value = getattr(args, flag, None)
        if value:
            config[key] = value
    return loop_common.apply_config_defaults(config)


def resolve_config(config: dict, repo_root: Path) -> dict:
    """Return a copy of config with all schema defaults, git remote, and stateDir resolved."""
    resolved = loop_common.apply_config_defaults(config)
    if not resolved.get("repo"):
        detected = remote_repo(repo_root)
        if detected:
            resolved["repo"] = detected
    if not resolved.get("project"):
        resolved["project"] = (
            str(resolved["repo"]).split("/")[-1] if resolved.get("repo") else repo_root.resolve().name
        )
    if not resolved.get("defaultBranch"):
        resolved["defaultBranch"] = current_branch(repo_root) or "main"
    raw_state = resolved.get("stateDir") or default_state_dir(str(resolved["project"]))
    resolved["stateDir"] = str(expand_state_dir(str(raw_state), base_dir=repo_root))
    return resolved


# --------------------------------------------------------------------------
# state dir and templates
# --------------------------------------------------------------------------


def state_files() -> dict[str, object]:
    return {
        "github.json": {"since": None},
        "social.json": {"seen": {"x": [], "discord": {}, "reddit": []}, "pending": []},
        "watch.json": [],
    }


def create_state(state_dir: Path) -> list[str]:
    created: list[str] = []
    for relative in ("", "desk", "desk/archive"):
        target = state_dir / relative if relative else state_dir
        if not target.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            created.append(str(target.resolve()))
    for name, payload in state_files().items():
        path = state_dir / name
        if not path.exists():
            lockfile.write_json(path, payload)
            created.append(str(path.resolve()))
    return created


def render_template(text: str, config: dict) -> str:
    values = {
        "project": str(config.get("project") or "project"),
        "repo": str(config.get("repo") or "owner/name"),
        "defaultBranch": str(config.get("defaultBranch") or "main"),
        "stateDir": str(config.get("stateDir") or default_state_dir("project")),
        "lessonsPath": str(config.get("lessonsPath") or "LESSONS.md"),
        "rulesPath": str(config.get("rulesPath") or ".agents/rules/acceptance.md"),
        "agentsPath": str(config.get("agentsPath") or "AGENTS.md"),
    }
    return re.sub(r"\{\{([A-Za-z]+)\}\}", lambda m: values.get(m.group(1), m.group(0)), text)


def template_text(name: str, config: dict, templates_dir: Path | None = None) -> str:
    directory = Path(templates_dir) if templates_dir else TEMPLATES_DIR
    path = directory / name
    try:
        raw = loop_common.read_text_strict(path)
    except loop_common.LoopFileError as error:
        raise UsageError(f"missing or unreadable template {error}") from error
    return render_template(raw, config)


def update_agents_block(repo_root: Path, config: dict, templates_dir: Path | None = None) -> tuple[bool, str]:
    """Insert or replace the loop-kit block. Returns (changed, detail)."""
    block = template_text("agents-block.md", config, templates_dir).strip()
    marked = f"{BLOCK_BEGIN}\n{block}\n{BLOCK_END}"
    raw_agents = config.get("agentsPath")
    path = _resolve_repo_file(
        repo_root, "AGENTS.md" if raw_agents is None else raw_agents, "agentsPath"
    )
    existing = ""
    if path.exists():
        try:
            existing = loop_common.read_text_strict(path)
        except loop_common.LoopFileError as error:
            raise UsageError(f"cannot read {error}") from error
    pattern = re.compile(
        re.escape(BLOCK_BEGIN) + r".*?" + re.escape(BLOCK_END),
        re.DOTALL,
    )
    match = pattern.search(existing)
    if match:
        if match.group(0) == marked:
            return False, f"{path} block already current"
        updated = pattern.sub(lambda _match: marked, existing, count=1)
    elif existing:
        updated = existing.rstrip("\n") + "\n\n" + marked + "\n"
    else:
        updated = marked + "\n"
    lockfile.write_text(path, updated)
    return True, f"{path} block written"


# --------------------------------------------------------------------------
# doctor
# --------------------------------------------------------------------------


def make_check(name: str, status: str, detail: str) -> dict:
    return {"name": name, "status": status, "detail": detail}


def run_gh(args: list[str], timeout: int = 30) -> tuple[int, str, str]:
    """The one place the doctor calls ``gh``; tests replace this.

    Output is decoded as UTF-8 with replacement: ``gh`` prints box-drawing and
    check-mark characters, and a Windows console code page cannot decode them.
    """
    try:
        result = subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return 127, "", str(error)
    return result.returncode, result.stdout or "", result.stderr or ""


_DEFAULT_RUN_GH = run_gh


def gh_version(runner=None) -> tuple[bool, str]:
    active_runner = runner or globals()["run_gh"]
    if active_runner is _DEFAULT_RUN_GH and not shutil.which("gh"):
        return False, "gh is not on PATH"
    code, stdout, stderr = active_runner(["--version"])
    if code != 0:
        first = (stderr.strip().splitlines() or ["no output"])[0]
        return False, f"gh --version exited {code}: {first[:120]}"
    lines = stdout.strip().splitlines()
    return True, lines[0] if lines else "gh (no version output)"


def gh_login(runner=None) -> tuple[bool, str]:
    active_runner = runner or globals()["run_gh"]
    if active_runner is _DEFAULT_RUN_GH and not shutil.which("gh"):
        return False, "gh is not on PATH"
    code, stdout, stderr = active_runner(["auth", "status"])
    text = (stdout or "") + (stderr or "")
    match = re.search(r"Logged in to [^\s]+ (?:account|as) ([^\s(]+)", text)
    if code == 0 and match:
        return True, f"logged in as {match.group(1)}"
    if match:
        return False, f"logged in as {match.group(1)} but gh auth status exited {code}"
    return False, "gh is not authenticated: run gh auth login"


def check_state_writable(state_dir: Path) -> tuple[bool, str]:
    probe = state_dir / ".loopkit-write-probe"
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        probe.write_text("probe\n", encoding="utf-8")
        probe.unlink()
    except OSError as error:
        return False, f"{state_dir} is not writable: {error}"
    return True, f"{state_dir} is writable"


def check_desk_renders(state_dir: Path) -> tuple[bool, str]:
    """Render an empty desk through the real renderer, into a throwaway file."""
    import desk as desk_cli  # sibling module

    desk = state_dir / "desk"
    probe = desk / ".loopkit-render-probe.html"
    try:
        desk.mkdir(parents=True, exist_ok=True)
        lockfile.write_text(probe, desk_cli.render_page([]))
        if not probe.is_file():
            return False, f"{probe} was not written"
    except OSError as error:
        return False, f"cannot render into {desk}: {error}"
    finally:
        try:
            probe.unlink()
        except OSError:
            pass
    return True, f"renders into {desk}"


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        return False


def _has_valid_agents_block(text: str) -> bool:
    begin = text.find(BLOCK_BEGIN)
    if begin == -1:
        return False
    end = text.find(BLOCK_END, begin + len(BLOCK_BEGIN))
    return end != -1


def _check_gh_rows(github_enabled: bool, runner) -> list[dict]:
    rows: list[dict] = []
    have_gh, gh_detail = gh_version(runner)
    if have_gh:
        rows.append(make_check("gh", "PASS", gh_detail))
        ok, detail = gh_login(runner)
        rows.append(make_check("gh auth", "PASS" if ok else ("FAIL" if github_enabled else "WARN"), detail))
    else:
        status = "FAIL" if github_enabled else "SKIP"
        detail = gh_detail if github_enabled else f"{gh_detail}; the github loop is disabled"
        rows.append(make_check("gh", status, detail))
        rows.append(make_check("gh auth", "SKIP", "no gh on PATH"))
    return rows


def _check_repo_and_state_rows(repo_root: Path, config: dict | None) -> list[dict]:
    rows: list[dict] = []
    if config is None:
        rows.append(
            make_check(
                "config",
                "FAIL",
                f"{config_path(repo_root)} is missing or not valid JSON: run loopkit.py init",
            )
        )
    else:
        rows.append(make_check("config", "PASS", f"{config_path(repo_root)} parses"))

    detected = remote_repo(repo_root)
    configured = str((config or {}).get("repo") or "")
    if not detected:
        rows.append(
            make_check(
                "repo",
                "SKIP" if not configured else "WARN",
                "no origin remote to compare against" if not configured else f"no origin remote; config says {configured}",
            )
        )
    elif not configured:
        rows.append(make_check("repo", "FAIL", f"config has no repo; origin is {detected}"))
    elif detected.lower() != configured.lower():
        rows.append(make_check("repo", "WARN", f"config {configured} != origin {detected}"))
    else:
        rows.append(make_check("repo", "PASS", f"{configured} matches origin"))

    if config is None:
        rows.append(make_check("state dir", "SKIP", "no config to name the state dir"))
        rows.append(make_check("desk renders", "SKIP", "no config to name the desk"))
        return rows

    state_dir = expand_state_dir(str(resolve_config(config, repo_root)["stateDir"]), base_dir=repo_root)
    if _is_inside(state_dir, repo_root):
        rows.append(make_check("state dir", "FAIL", f"{state_dir} must live outside {repo_root}"))
        rows.append(make_check("desk renders", "SKIP", "state dir is inside the repository"))
    else:
        ok, detail = check_state_writable(state_dir)
        rows.append(make_check("state dir", "PASS" if ok else "FAIL", detail))
        if ok:
            ok_render, detail_render = check_desk_renders(state_dir)
            rows.append(make_check("desk renders", "PASS" if ok_render else "FAIL", detail_render))
        else:
            rows.append(make_check("desk renders", "SKIP", "state dir is not writable"))
    return rows


def _check_repo_files_rows(repo_root: Path, config: dict | None) -> list[dict]:
    rows: list[dict] = []
    for key, label in (("lessonsPath", "lessons file"), ("rulesPath", "rules file")):
        relative = (config or {}).get(key)
        if relative is None or relative == "":
            rows.append(make_check(label, "FAIL", f"config has no {key}"))
            continue
        try:
            target = _resolve_repo_file(repo_root, relative, key)
        except UsageError as error:
            rows.append(make_check(label, "FAIL", str(error)))
            continue
        if target.is_file():
            rows.append(make_check(label, "PASS", str(target)))
        else:
            rows.append(make_check(label, "FAIL", f"{target} is missing: run loopkit.py init"))

    try:
        raw_agents = (config or {}).get("agentsPath")
        agents_path = _resolve_repo_file(
            repo_root, "AGENTS.md" if raw_agents is None else raw_agents, "agentsPath"
        )
    except UsageError as error:
        rows.append(make_check("AGENTS.md block", "FAIL", str(error)))
        return rows
    if not agents_path.is_file():
        rows.append(make_check("AGENTS.md block", "FAIL", f"{agents_path} is missing"))
    else:
        try:
            text = loop_common.read_text_strict(agents_path)
        except loop_common.LoopFileError as error:
            rows.append(make_check("AGENTS.md block", "FAIL", f"{agents_path} is unreadable: {error}"))
        else:
            if _has_valid_agents_block(text):
                rows.append(make_check("AGENTS.md block", "PASS", f"{agents_path} carries the loop-kit block"))
            else:
                rows.append(make_check("AGENTS.md block", "FAIL", f"{agents_path} has no loop-kit block: run loopkit.py init"))
    return rows


def _check_suite_rows(loops: dict, github_enabled: bool, suite_root: Path) -> list[dict]:
    rows: list[dict] = []
    for name, values in loops.items():
        if not isinstance(values, dict) or not values.get("enabled"):
            continue
        skill_dir_name = LOOP_SKILL_DIRS.get(name, f"loop-{name}")
        directory = suite_root / skill_dir_name
        if (directory / "SKILL.md").is_file():
            rows.append(make_check(f"skill {name}", "PASS", str(directory)))
        else:
            rows.append(
                make_check(
                    f"skill {name}",
                    "FAIL",
                    f"{directory} is missing: {install_command([skill_dir_name])}",
                )
            )
    if github_enabled:
        watcher = suite_root / LOOP_SKILL_DIRS["triage-github"] / "scripts" / "watch-prs.py"
        if watcher.is_file():
            rows.append(make_check("watcher", "PASS", str(watcher)))
        else:
            rows.append(make_check("watcher", "FAIL", f"{watcher} is missing"))
    else:
        rows.append(make_check("watcher", "SKIP", "the github loop is disabled"))
    return rows


def collect_checks(
    repo_root: Path,
    config: dict | None,
    runner=None,
    suite_root: Path | None = None,
) -> list[dict]:
    """Check the install."""
    checks: list[dict] = []
    version = sys.version_info
    if version >= (3, 9):
        checks.append(make_check("python", "PASS", f"{version.major}.{version.minor}.{version.micro}"))
    else:
        checks.append(make_check("python", "FAIL", f"{version.major}.{version.minor} is older than 3.9"))

    effective_config: dict | None = None
    if isinstance(config, dict):
        effective_config = loop_common.apply_config_defaults(config)
        # Preserve explicitly provided empty/non-string path values so malformed configs fail doctor.
        for key in ("lessonsPath", "rulesPath", "agentsPath"):
            if key in config:
                effective_config[key] = config[key]

    loops = effective_config.get("loops") if isinstance(effective_config, dict) else {}
    loops = loops if isinstance(loops, dict) else {}
    triage_cfg = loops.get("triage-github")
    nightly_cfg = loops.get("nightly-review")
    triage_enabled = bool(triage_cfg.get("enabled")) if isinstance(triage_cfg, dict) else False
    nightly_enabled = bool(nightly_cfg.get("enabled")) if isinstance(nightly_cfg, dict) else False
    gh_required = triage_enabled or nightly_enabled

    checks.extend(_check_gh_rows(gh_required, runner))
    checks.extend(_check_repo_and_state_rows(repo_root, effective_config))
    checks.extend(_check_repo_files_rows(repo_root, effective_config))
    checks.extend(_check_suite_rows(loops, triage_enabled, Path(suite_root) if suite_root else SUITE_ROOT))
    return checks


def worst(checks: list[dict]) -> int:
    return EXIT_FAIL if any(check["status"] == "FAIL" for check in checks) else EXIT_OK


def print_checks(checks: list[dict]) -> None:
    width = max((len(check["name"]) for check in checks), default=4)
    for check in checks:
        print(f"{check['status']:4} {check['name']:<{width}}  {check['detail']}")


# --------------------------------------------------------------------------
# scheduler lines
# --------------------------------------------------------------------------


def cron_for_interval(interval: str) -> str:
    text = str(interval or "").strip().lower()
    match = re.fullmatch(r"(\d+)\s*([mhd])", text)
    if not match:
        return f"# unknown interval {interval!r}: schedule this loop by hand"
    value, unit = int(match.group(1)), match.group(2)
    if value <= 0:
        return f"# unknown interval {interval!r}: interval must be positive"
    if unit == "m":
        if value < 60:
            return f"*/{value} * * * *"
        if value == 60:
            return "0 * * * *"
        if value % 60 == 0 and value // 60 < 24:
            return f"0 */{value // 60} * * *"
        return f"# non-cron interval {interval!r}: schedule this loop by hand"
    if unit == "h":
        if value == 1:
            return "0 * * * *"
        if value < 24:
            return f"0 */{value} * * *"
        if value == 24:
            return "0 3 * * *"
        return f"# non-cron interval {interval!r}: schedule this loop by hand"
    if value == 1:
        return "0 3 * * *"
    if value <= 31:
        return f"0 3 */{value} * *"
    return f"# non-cron interval {interval!r}: schedule this loop by hand"


def scheduler_lines(config: dict) -> list[str]:
    lines = [f"{SEND_CHECK_CRON}  # desk send check: post approved cards within five minutes"]
    loops = config.get("loops") if isinstance(config.get("loops"), dict) else {}
    for name in ("triage-github", "watch-social", "nightly-review"):
        values = loops.get(name) if isinstance(loops.get(name), dict) else {}
        interval = str(values.get("interval") or LOOP_DEFAULTS[name]["interval"])
        if values.get("enabled"):
            lines.append(f"{cron_for_interval(interval)}  # {name} tick (every {interval})")
        else:
            lines.append(f"# {name} is disabled in .loop/config.json (interval {interval})")
    return lines


SKILLS_PACKAGE = "oldwinter/skills"


def install_command(skill_names: list[str]) -> str:
    """The real install command for the skills this kit does not ship."""
    names = " ".join(skill_names)
    return f"npx --yes skills@latest add {SKILLS_PACKAGE} --skill loop-kit {names}"


def next_steps(config: dict, suite_root: Path) -> list[str]:
    """What the user does next: install what is missing, then arm a scheduler."""
    missing = [
        LOOP_SKILL_DIRS[name]
        for name in ("triage-github", "watch-social", "nightly-review")
        if not (Path(suite_root) / LOOP_SKILL_DIRS[name] / "SKILL.md").is_file()
    ]
    lines: list[str] = []
    if missing:
        lines.append("Install the sibling skills next to loop-kit:")
        lines.append(f"  {install_command(missing)}")
        lines.append(f"  (installs into {suite_root}, where this loop-kit lives)")
    else:
        lines.append("All three tick skills are installed next to loop-kit.")
    lines.append("Arm one scheduler line per loop (see <kit-dir>/references/harnesses.md):")
    lines.extend(f"  {line}" for line in scheduler_lines(config))
    return lines


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------


def cmd_init(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    if not repo_root.is_dir():
        raise UsageError(f"{repo_root} is not a directory")
    existing = load_config(repo_root)
    if config_path(repo_root).exists() and existing is None and not args.force:
        raise UsageError(f"{config_path(repo_root)} exists but is not valid JSON: fix it or pass --force")
    config = build_config(existing, args, repo_root)
    state_dir = expand_state_dir(str(config["stateDir"]), base_dir=repo_root)
    if _is_inside(state_dir, repo_root):
        raise UsageError(
            f"state directory {state_dir} must live outside repository {repo_root}; "
            "pass an external --state-dir"
        )
    resolved_targets: dict[str, Path] = {}
    for key in (*TEMPLATE_FILES.keys(), "agentsPath"):
        resolved_targets[key] = _resolve_repo_file(repo_root, config.get(key), key)
    lockfile.write_json(config_path(repo_root), config)
    print(f"config   {config_path(repo_root)}")
    for created in create_state(state_dir):
        print(f"state    {created}")
    templates_dir = Path(args.templates) if args.templates else None
    for key, template_name in TEMPLATE_FILES.items():
        target = resolved_targets[key]
        if target.exists():
            print(f"kept     {target} (already there)")
            continue
        lockfile.write_text(target, template_text(template_name, config, templates_dir))
        print(f"template {target}")
    changed, detail = update_agents_block(repo_root, config, templates_dir)
    print(("wrote    " if changed else "kept     ") + detail)

    print("")
    suite_root = Path(args.suite_root).resolve() if args.suite_root else SUITE_ROOT
    checks = collect_checks(repo_root, config, suite_root=suite_root)
    print_checks(checks)
    failures = [check for check in checks if check["status"] == "FAIL"]
    print("")
    if failures:
        print(f"{len(failures)} check(s) FAIL: fix them before arming a scheduler.")
    else:
        print("doctor: no FAIL rows.")
    print("")
    for line in next_steps(config, suite_root):
        print(line)
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    config = load_config(repo_root)
    suite_root = Path(args.suite_root).resolve() if args.suite_root else SUITE_ROOT
    checks = collect_checks(repo_root, config, suite_root=suite_root)
    if args.json:
        print(json.dumps({"checks": checks, "exit": worst(checks)}, indent=2, sort_keys=True))
    else:
        print_checks(checks)
        failed = [check["name"] for check in checks if check["status"] == "FAIL"]
        print("doctor: FAIL " + ", ".join(failed) if failed else "doctor: no FAIL rows.")
    return worst(checks)


def _require_config(repo_root: Path) -> dict:
    try:
        found = loop_common.find_config(repo_root, walk_parents=False)
    except loop_common.LoopFileError as error:
        raise UsageError(f"invalid .loop/config.json: {error}") from error
    if found is None:
        raise UsageError(f"{config_path(repo_root)} is missing: run loopkit.py init")
    return found[1]


def cmd_status(args: argparse.Namespace) -> int:
    import desk as desk_cli  # sibling module

    repo_root = Path(args.repo_root).resolve()
    config = _require_config(repo_root)
    resolved = resolve_config(config, repo_root)
    state_dir = expand_state_dir(str(resolved["stateDir"]), base_dir=repo_root)
    desk = state_dir / "desk"
    cards: dict[str, int] = {}
    for card in desk_cli.read_cards(desk):
        status = str(card.get("status") or "unknown")
        cards[status] = cards.get(status, 0) + 1

    loops = resolved.get("loops") if isinstance(resolved.get("loops"), dict) else {}
    lock_names: list[str] = [str(name) for name in loops]
    seen_names = set(lock_names)
    if state_dir.is_dir():
        for path in sorted(state_dir.glob(f"tick-*{lockfile.LOCK_SUFFIX}")):
            stem = path.name[len("tick-") : -len(lockfile.LOCK_SUFFIX)]
            if stem and stem not in seen_names:
                seen_names.add(stem)
                lock_names.append(stem)

    locks = [lockfile.lock_state(state_dir, name) for name in lock_names]
    report = {
        "project": resolved.get("project"),
        "repo": resolved.get("repo"),
        "defaultBranch": resolved.get("defaultBranch"),
        "stateDir": str(state_dir),
        "configPath": str(config_path(repo_root)),
        "cards": cards,
        "locks": [
            {
                "name": lock["name"],
                "held": lock["held"],
                "stale": lock["stale"],
                "ageSeconds": lock["ageSeconds"],
            }
            for lock in locks
        ],
    }
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
        return EXIT_OK
    print(f"project      {report['project']}")
    print(f"repo         {report['repo']}")
    print(f"branch       {report['defaultBranch']}")
    print(f"state        {report['stateDir']}")
    print(f"config       {report['configPath']}")
    if cards:
        for status in sorted(cards):
            print(f"cards        {status}: {cards[status]}")
    else:
        print("cards        none")
    for lock in report["locks"]:
        if lock["held"]:
            age = "" if lock["ageSeconds"] is None else f", {int(lock['ageSeconds'])}s old"
            print(f"lock         {lock['name']}: held{' (stale)' if lock['stale'] else ''}{age}")
        else:
            print(f"lock         {lock['name']}: free")
    return EXIT_OK


def cmd_config(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    config = _require_config(repo_root)
    resolved = resolve_config(config, repo_root)
    print(json.dumps(resolved, indent=2, sort_keys=True))
    return EXIT_OK


def cmd_lock(args: argparse.Namespace) -> int:
    if args.stale_seconds < 0:
        raise UsageError(f"--stale-seconds must be >= 0 (got {args.stale_seconds})")
    repo_root = Path(args.repo_root).resolve()
    try:
        state_dir = loop_common.resolve_state_dir(args.state, repo_root, walk_parents=False)
    except loop_common.LoopFileError as error:
        raise UsageError(f"invalid .loop/config.json: {error}") from error
    if state_dir is None:
        raise UsageError(
            f"no state directory for lock: run loopkit.py init in {repo_root}, pass --state, or set LOOP_STATE"
        )
    name = args.name
    try:
        lockfile.lock_path(state_dir, name)
    except ValueError as error:
        raise UsageError(str(error)) from error

    if args.action == "acquire":
        result = lockfile.acquire(state_dir, name, stale_seconds=args.stale_seconds)
        if args.json:
            print(json.dumps(result, indent=2, sort_keys=True, default=str))
            return EXIT_OK if result["ok"] else EXIT_STATE
        if not result["ok"]:
            current = result.get("current") or {}
            payload = current.get("payload") or {}
            print(
                f"lock {name} is held by pid {payload.get('pid', '?')} on "
                f"{payload.get('host', '?')} since {payload.get('acquiredAt', '?')}",
                file=sys.stderr,
            )
            return EXIT_STATE
        if result.get("tookOver"):
            previous = result.get("previous") or {}
            age = result.get("previousAgeSeconds")
            print(
                f"took over lock {name} from pid {previous.get('pid', '?')} "
                f"(age {int(age) if age is not None else '?'}s > {args.stale_seconds}s)"
            )
        else:
            print(f"acquired lock {name}")
        return EXIT_OK
    if args.action == "release":
        result = lockfile.release(state_dir, name, token=args.token)
        if args.json:
            print(json.dumps(result, indent=2, sort_keys=True, default=str))
            return EXIT_OK if result["ok"] else EXIT_STATE
        if not result["ok"]:
            print(f"lock {name}: {result['reason']}", file=sys.stderr)
            return EXIT_STATE
        print(f"released lock {name}")
        return EXIT_OK
    state = lockfile.lock_state(state_dir, name, stale_seconds=args.stale_seconds)
    if args.json:
        print(json.dumps(state, indent=2, sort_keys=True, default=str))
        return EXIT_OK
    if not state["held"]:
        print(f"lock {name}: free")
        return EXIT_OK
    age = state["ageSeconds"]
    print(
        f"lock {name}: held{' (stale)' if state['stale'] else ''}"
        f"{'' if age is None else f', {int(age)}s old'}"
    )
    return EXIT_OK


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="loopkit.py", description="loop-kit runtime for the maintenance-loop suite.")
    parser.add_argument("--repo-root", default=".", help="repository root (default: the current directory)")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="write config, state dir, templates and the AGENTS.md block")
    init.add_argument("--repo", default=None, help="owner/name (default: parsed from git origin)")
    init.add_argument("--project", default=None, help="project name (default: the repo name)")
    init.add_argument("--state-dir", default=None, help="state directory (default: ~/.local/state/<project>-loops)")
    init.add_argument("--lessons", default=None, help="lessons file path in the repo")
    init.add_argument("--rules", default=None, help="acceptance rules path in the repo")
    init.add_argument("--agents", default=None, help="agents file to mark")
    init.add_argument("--default-branch", default=None, help="branch a tick works from")
    init.add_argument("--templates", default=None, help="template directory override (testing)")
    init.add_argument(
        "--suite-root",
        default=None,
        help="directory the sibling skills are installed into (default: this loop-kit skill's parent)",
    )
    init.add_argument("--force", action="store_true", help="overwrite an unparsable config")
    init.set_defaults(func=cmd_init)

    doctor = sub.add_parser("doctor", help="check the install")
    doctor.add_argument("--json", action="store_true")
    doctor.add_argument(
        "--suite-root",
        default=None,
        help="directory the sibling skills are installed into (default: this loop-kit skill's parent)",
    )
    doctor.set_defaults(func=cmd_doctor)

    status = sub.add_parser("status", help="show config, card counts and locks")
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=cmd_status)

    config = sub.add_parser("config", help="print the resolved config")
    config.add_argument("--json", action="store_true")
    config.set_defaults(func=cmd_config)

    lock = sub.add_parser("lock", help="tick lock")
    lock.add_argument("action", choices=("acquire", "release", "status"))
    lock.add_argument("--name", required=True, help="loop name")
    lock.add_argument("--state", default=None, help="state directory override (default: config stateDir, else $LOOP_STATE)")
    lock.add_argument("--stale-seconds", type=int, default=lockfile.DEFAULT_STALE_SECONDS)
    lock.add_argument("--token", default=None, help="ownership token for release")
    lock.add_argument("--json", action="store_true")
    lock.set_defaults(func=cmd_lock)

    return parser


def main(argv: list[str] | None = None) -> int:
    _reconfigure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except UsageError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
