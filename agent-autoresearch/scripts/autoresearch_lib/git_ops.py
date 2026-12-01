"""Git plumbing used by agent-autoresearch to snapshot, commit, and revert trials."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from autoresearch_lib.common import ARError, SESSION


def git(
    repo: Path,
    *args: str,
    env: Optional[Dict[str, str]] = None,
    input_text: Optional[str] = None,
    check: bool = True,
) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            input=input_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
    except OSError as exc:
        raise ARError(f"git is unavailable: {exc}") from exc
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise ARError(f"git {' '.join(args)} failed: {detail}")
    return proc


def git_bytes(repo: Path, *args: str) -> bytes:
    """Run git and return raw stdout bytes (preserves non-UTF-8 file contents in patches)."""
    try:
        proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    except OSError as exc:
        raise ARError(f"git is unavailable: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).decode("utf-8", "replace").strip()
        raise ARError(f"git {' '.join(args)} failed: {detail}")
    return proc.stdout


def find_repo(path: Optional[str]) -> Path:
    start = Path(path or os.getcwd()).expanduser().resolve()
    try:
        proc = subprocess.run(
            ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        raise ARError(f"git is unavailable: {exc}") from exc
    if proc.returncode != 0:
        raise ARError(
            f"{start} is not inside a git repository. Autoresearch keeps and reverts "
            "experiments with git: run `git init && git add -A && git commit -m baseline` first."
        )
    return Path(proc.stdout.strip()).resolve()


def git_path(repo: Path, name: str) -> Path:
    path = Path(git(repo, "rev-parse", "--git-path", name).stdout.strip())
    return path if path.is_absolute() else repo / path


def head_sha(repo: Path) -> str:
    proc = git(repo, "rev-parse", "--verify", "HEAD", check=False)
    if proc.returncode != 0:
        raise ARError("the repository has no commits yet; commit the starting state first")
    return proc.stdout.strip()


def tree_of(repo: Path, rev: str) -> str:
    return git(repo, "rev-parse", f"{rev}^{{tree}}").stdout.strip()


def branch_name(repo: Path) -> Optional[str]:
    proc = git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def is_ancestor(repo: Path, older: str, newer: str) -> bool:
    return git(repo, "merge-base", "--is-ancestor", older, newer, check=False).returncode == 0


def snapshot(repo: Path) -> str:
    """Tree object for the whole working tree (untracked files included), index untouched."""
    index = git_path(repo, "index")
    with tempfile.TemporaryDirectory(prefix="autoresearch-") as tmp:
        tmp_index = Path(tmp) / "index"
        if index.exists():
            # copy2 keeps the index mtime, so git's racy-entry check still re-hashes fresh edits
            shutil.copy2(index, tmp_index)
        env = dict(os.environ, GIT_INDEX_FILE=str(tmp_index))
        git(repo, "add", "-A", "--", ".", env=env)
        return git(repo, "write-tree", env=env).stdout.strip()


def diff_paths(repo: Path, old: str, new: str) -> List[str]:
    out = git(repo, "diff", "--name-only", "-z", "--no-renames", old, new).stdout
    return [path for path in out.split("\0") if path]


def commit_env(repo: Path) -> Dict[str, str]:
    env = dict(os.environ)
    for var, role in (("GIT_AUTHOR_IDENT", "AUTHOR"), ("GIT_COMMITTER_IDENT", "COMMITTER")):
        if git(repo, "var", var, check=False).returncode != 0:
            env.setdefault(f"GIT_{role}_NAME", "agent-autoresearch")
            env.setdefault(f"GIT_{role}_EMAIL", "agent-autoresearch@localhost")
    return env


def commit_tree(repo: Path, tree: str, parent: str, head: str, branch: str, message: str) -> str:
    """Commit `tree` on top of `parent` and move the branch there; working tree untouched."""
    sha = git(
        repo, "commit-tree", tree, "-p", parent, "-F", "-", env=commit_env(repo), input_text=message
    ).stdout.strip()
    git(repo, "update-ref", "-m", "autoresearch: keep", f"refs/heads/{branch}", sha, head)
    git(repo, "reset", "-q")
    return sha


def revert_to(repo: Path, sha: str) -> None:
    git(repo, "reset", "-q", "--hard", sha)
    git(repo, "clean", "-q", "-fd", "-e", f"/{SESSION}/")


def ensure_excluded(repo: Path) -> None:
    exclude = git_path(repo, "info/exclude")
    line = f"/{SESSION}/"
    existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if line in existing.splitlines():
        return
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open("a", encoding="utf-8") as handle:
        if existing and not existing.endswith("\n"):
            handle.write("\n")
        handle.write(f"# agent-autoresearch session state\n{line}\n")
