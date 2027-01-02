"""Delete a manifest of paths without following junctions or symlinks, with a per-path receipt.

Usage: python safe_delete.py manifest.json receipt.json
manifest.json: [{"path": "C:\\...", "note": "why"}, ...]
Refuses drive roots, critical system roots, shallow/relative paths, placeholder
paths, and user profile roots. Reports removed/partial/missing/refused per path.
"""

from __future__ import annotations

import argparse
import json
import ntpath
import os
import posixpath
import re
import shutil
import stat
import sys
import time

REPARSE = 0x400
IS_NAME_SURROGATE_BIT = 0x20000000
FILE_ATTRIBUTE_DIRECTORY = 0x10
MIN_COMPONENTS = 2

WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:")
WIN_ABS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
CRITICAL_WINDOWS_ROOTS = frozenset(
    {
        "windows",
        "program files",
        "program files (x86)",
        "programdata",
        "users",
        "system volume information",
        "recovery",
        "$recycle.bin",
        "perflogs",
    }
)


def reconfigure_stdio() -> None:
    """Ensure stdout/stderr use UTF-8 with replacement (prevents Windows CP1252 crashes)."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _strip_extended_prefix(p: str) -> str:
    if p.startswith("\\\\?\\UNC\\") or p.startswith("\\\\?\\unc\\"):
        return "\\\\" + p[8:]
    if p.startswith("\\\\?\\") or p.startswith("\\\\.\\") or p.startswith("\\??\\"):
        return p[4:]
    return p


def io(p: str) -> str:
    """Return an OS-ready path, applying the Windows extended-length prefix on Windows."""
    if os.name != "nt":
        return os.path.abspath(p)
    if p.startswith("\\\\?\\"):
        return p
    abs_path = os.path.abspath(p)
    if abs_path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + abs_path[2:]
    return "\\\\?\\" + abs_path


def _is_reparse_stat(st: os.stat_result) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    if not (attrs & REPARSE):
        return False
    tag = getattr(st, "st_reparse_tag", 0)
    # Only treat name-surrogate reparse points (symlinks, mount points / junctions) as links;
    # non-surrogate reparse points such as WOF-compressed regular files are regular files.
    if tag:
        return bool(tag & IS_NAME_SURROGATE_BIT)
    return True


def is_reparse(p: str) -> bool:
    """Return True if path is a symlink or Windows name-surrogate reparse point / junction."""
    try:
        st = os.lstat(io(p))
    except OSError:
        return False
    return _is_reparse_stat(st)


def _has_reparse_ancestor(p: str) -> bool:
    """Return True if any existing strict ancestor directory of p is a symlink or junction."""
    cur = os.path.dirname(os.path.abspath(p))
    while cur:
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        # On POSIX (especially macOS), top-level OS roots like /var -> /private/var,
        # /tmp -> /private/tmp, and /home are system compatibility symlinks; skip depth-1
        # roots here (realpath checks still enforce lexical guards on the resolved target).
        if os.name != "nt" and parent == "/":
            break
        if is_reparse(cur):
            return True
        cur = parent
    return False


def _unlink_reparse(p: str) -> None:
    """Remove a symlink or junction itself without touching its target."""
    native = io(p)
    if os.name == "nt":
        try:
            st = os.lstat(native)
        except OSError:
            os.rmdir(native)
            return
        is_dir_link = stat.S_ISDIR(st.st_mode) or bool(
            getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_DIRECTORY
        )
        if is_dir_link:
            try:
                os.rmdir(native)
                return
            except OSError:
                os.unlink(native)
                return
    os.unlink(native)


def depth(p: str) -> int:
    """Count path components (drive/root anchor counts as 1)."""
    body = _strip_extended_prefix(p.strip())
    if not body:
        return 0
    if WIN_DRIVE_RE.match(body) or body.startswith("\\\\"):
        norm = ntpath.normpath(body)
        return len([x for x in norm.split("\\") if x])
    if body.startswith("/"):
        norm = posixpath.normpath(body)
        return 1 + len([x for x in norm.split("/") if x])
    norm = os.path.normpath(body)
    sep = "\\" if "\\" in norm and "/" not in norm else "/"
    return len([x for x in norm.split(sep) if x and x != "."])


def _posix_profile_roots() -> set[str]:
    roots: set[str] = set()
    candidates = [
        os.environ.get("HOME", ""),
        os.environ.get("USERPROFILE", ""),
        os.path.expanduser("~"),
    ]
    for raw in candidates:
        if raw and raw.startswith("/"):
            norm = posixpath.normpath(raw)
            roots.add(norm)
            if os.name != "nt":
                try:
                    roots.add(os.path.realpath(norm))
                except OSError:
                    pass
    return roots


def _windows_profile_roots() -> set[str]:
    roots: set[str] = set()
    candidates = [os.environ.get("USERPROFILE", "")]
    if os.name == "nt":
        candidates.append(os.path.expanduser("~"))
    for raw in candidates:
        stripped = _strip_extended_prefix(raw.strip())
        if stripped and WIN_ABS_DRIVE_RE.match(stripped):
            roots.add(ntpath.normpath(stripped).lower())
    return roots


def _refuse_lexical(p: object) -> str | None:
    """Lexical path-guard check (independent of live filesystem symlink resolution)."""
    if not isinstance(p, str) or not p.strip():
        return "refused: empty path"
    raw = p.strip()
    if raw.startswith("//") and not raw.startswith("///"):
        # Forward-slash UNC path such as //server/share (Windows resolves to \\server\share)
        raw = "\\\\" + raw[2:].replace("/", "\\")
    if raw.startswith("\\\\.\\") or raw.startswith("\\??\\"):
        stripped_dev = _strip_extended_prefix(raw)
        if not WIN_ABS_DRIVE_RE.match(stripped_dev):
            return "refused: device path"
    body = _strip_extended_prefix(raw)
    if "<" in body or ">" in body:
        return "refused: placeholder path"

    if WIN_DRIVE_RE.match(body):
        if not WIN_ABS_DRIVE_RE.match(body):
            return "refused: relative path"
        norm = ntpath.normpath(body)
        parts = [x for x in norm.split("\\") if x]
        if len(parts) < MIN_COMPONENTS:
            return "refused: drive root"
        if len(parts) == 2 and parts[1].lower() in CRITICAL_WINDOWS_ROOTS:
            return "refused: critical root"
        if len(parts) == 3 and parts[1].lower() == "users":
            return "refused: user profile root"
        if norm.lower() in _windows_profile_roots():
            return "refused: user profile root"
        return None

    if body.startswith("\\\\"):
        norm = ntpath.normpath(body)
        parts = [x for x in norm.split("\\") if x]
        if len(parts) <= 2:
            return "refused: drive root"
        return None

    if body.startswith("/"):
        norm = posixpath.normpath(body)
        parts = [x for x in norm.split("/") if x]
        if len(parts) == 0:
            return "refused: drive root"
        if len(parts) == 1:
            return "refused: shallow path"
        if len(parts) == 2 and parts[0].lower() in {"users", "home"}:
            return "refused: user profile root"
        profiles = _posix_profile_roots()
        if norm in profiles:
            return "refused: user profile root"
        return None

    return "refused: relative path"


def refuse_reason(p: object) -> str | None:
    """Return a refusal reason string if path is unsafe to delete, or None if allowed."""
    lexical = _refuse_lexical(p)
    if lexical is not None:
        return lexical
    assert isinstance(p, str)
    raw = p.strip()
    is_local_style = (
        os.name == "nt" and (WIN_ABS_DRIVE_RE.match(_strip_extended_prefix(raw)) or raw.startswith("\\\\"))
    ) or (os.name != "nt" and raw.startswith("/"))
    if is_local_style:
        if _has_reparse_ancestor(raw):
            return "refused: ancestor is symlink or reparse point"
        # Do not resolve a leaf symlink/junction itself — deleting a top-level link is allowed
        # because nuke() unlinks only the link itself without touching its target.
        if not is_reparse(raw):
            try:
                real = os.path.realpath(raw)
            except OSError:
                real = ""
            if real:
                real_reason = _refuse_lexical(real)
                if real_reason is not None:
                    return real_reason
    return None


def size(p: str) -> tuple[int, int]:
    """Measure bytes and file count without following symlinks or reparse points."""
    try:
        st = os.lstat(io(p))
    except OSError:
        return 0, 0
    if _is_reparse_stat(st):
        return 0, 0
    if not stat.S_ISDIR(st.st_mode):
        return st.st_size, 1
    total = files = 0
    stack = [p]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(io(cur)) as it:
                for e in it:
                    try:
                        if is_reparse(e.path):
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        pass
        except OSError:
            pass
    return total, files


def _unlink_file(path: str, st: dict[str, int]) -> None:
    native = io(path)
    try:
        os.unlink(native)
        st["files"] += 1
    except OSError:
        try:
            os.chmod(native, stat.S_IWRITE | stat.S_IREAD)
            os.unlink(native)
            st["files"] += 1
        except OSError:
            st["locked"] += 1


def _chmod_dir_writable(native: str) -> None:
    try:
        os.chmod(native, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    except OSError:
        pass


def nuke(p: str, st: dict[str, int]) -> None:
    """Recursively delete p bottom-up without descending into symlinks or junctions."""
    if is_reparse(p):
        try:
            _unlink_reparse(p)
            st["junctions"] += 1
        except OSError:
            st["locked"] += 1
        return
    native = io(p)
    try:
        meta = os.lstat(native)
    except OSError:
        return
    if not stat.S_ISDIR(meta.st_mode):
        _unlink_file(p, st)
        return
    try:
        with os.scandir(native) as it:
            entries = list(it)
    except OSError:
        _chmod_dir_writable(native)
        try:
            with os.scandir(native) as it:
                entries = list(it)
        except OSError:
            st["locked"] += 1
            return
    if entries:
        _chmod_dir_writable(native)
    locked_before = st["locked"]
    for e in entries:
        cp = e.path
        try:
            if is_reparse(cp):
                try:
                    _unlink_reparse(cp)
                    st["junctions"] += 1
                except OSError:
                    st["locked"] += 1
            elif e.is_dir(follow_symlinks=False):
                nuke(cp, st)
            else:
                _unlink_file(cp, st)
        except OSError:
            st["locked"] += 1
    # Remove this directory after its children, so the tree collapses bottom-up.
    try:
        os.rmdir(native)
        st["dirs"] = st.get("dirs", 0) + 1
    except OSError:
        _chmod_dir_writable(native)
        try:
            os.rmdir(native)
            st["dirs"] = st.get("dirs", 0) + 1
        except OSError:
            # Count directory rmdir denial only when children weren't already locked
            # (otherwise ENOTEMPTY is just the consequence of the locked child).
            if st["locked"] == locked_before:
                st["locked"] += 1


def _nearest_existing_dir(path: str) -> str:
    cur = os.path.abspath(path)
    while cur:
        if os.path.isdir(cur):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return "C:\\" if os.name == "nt" else "/"


def _usage_anchor(manifest: list[dict], out_path: str) -> str:
    targets = {
        os.path.normcase(os.path.abspath(item["path"]))
        for item in manifest
        if isinstance(item, dict) and isinstance(item.get("path"), str) and refuse_reason(item["path"]) is None
    }
    for item in manifest:
        p = item.get("path") if isinstance(item, dict) else None
        if isinstance(p, str) and refuse_reason(p) is None:
            abs_p = os.path.abspath(p)
            if os.name == "nt":
                drive = os.path.splitdrive(abs_p)[0]
                if drive:
                    root = drive + "\\"
                    if os.path.exists(root):
                        return root
            cur = os.path.dirname(abs_p)
            while cur:
                if os.path.isdir(cur) and os.path.normcase(cur) not in targets:
                    return cur
                parent = os.path.dirname(cur)
                if parent == cur:
                    break
                cur = parent
    return _nearest_existing_dir(os.path.dirname(os.path.abspath(out_path)))


def _validate_receipt_path(out_path: str, *, overwrite: bool = False) -> None:
    abs_out = os.path.abspath(out_path)
    parent = os.path.dirname(abs_out)
    if not parent or not os.path.isdir(parent):
        raise FileNotFoundError(f"Receipt parent directory does not exist: {parent}")
    if not overwrite and os.path.lexists(abs_out):
        raise FileExistsError(f"Receipt already exists (pass --force to overwrite): {out_path}")


def process_manifest(manifest: list[dict], out_path: str, *, overwrite: bool = False) -> dict:
    _validate_receipt_path(out_path, overwrite=overwrite)
    anchor = _usage_anchor(manifest, out_path)
    before = shutil.disk_usage(anchor).free
    rows: list[dict] = []
    total = 0
    t0 = time.time()

    for item in manifest:
        if not isinstance(item, dict) or "path" not in item:
            rows.append({"item": item, "outcome": "refused: malformed entry"})
            continue
        raw_p = item["path"]
        reason = refuse_reason(raw_p)
        if reason is not None:
            rows.append({**item, "outcome": reason})
            continue
        assert isinstance(raw_p, str)
        p = raw_p.strip()
        if not os.path.lexists(io(p)):
            rows.append({**item, "outcome": "missing"})
            continue
        b, _ = size(p)
        st = {"files": 0, "junctions": 0, "locked": 0}
        try:
            nuke(p, st)
        except OSError as exc:
            rows.append({**item, "outcome": f"error: {exc}"})
            continue
        still_exists = os.path.lexists(io(p))
        left, _ = size(p) if still_exists else (0, 0)
        got = max(b - left, 0)
        total += got
        rows.append(
            {
                **item,
                "outcome": "removed" if not still_exists else "partial",
                "bytes": b,
                "removed_bytes": got,
                "files": st["files"],
                "junctions": st["junctions"],
                "locked": st["locked"],
            }
        )

    after = shutil.disk_usage(_nearest_existing_dir(anchor)).free
    receipt = {
        "elapsed_s": round(time.time() - t0, 1),
        "targets": len(manifest),
        "removed_gib": round(total / 1024**3, 2),
        "free_delta_gib": round((after - before) / 1024**3, 2),
        "locked_files": sum(r.get("locked", 0) for r in rows),
        "rows": rows,
    }
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(receipt, fh, ensure_ascii=False, indent=1)
    return receipt


def main(argv: list[str] | None = None) -> int:
    reconfigure_stdio()
    parser = argparse.ArgumentParser(
        description="Delete a manifest of paths without following junctions or symlinks, writing a per-path receipt."
    )
    parser.add_argument("manifest", help="Path to manifest JSON array of {path, note} objects")
    parser.add_argument("receipt", help="Path to write receipt JSON output")
    parser.add_argument("--force", action="store_true", help="Overwrite an existing receipt file")
    args = parser.parse_args(argv)

    with open(args.manifest, encoding="utf-8") as fh:
        manifest = json.load(fh)
    if not isinstance(manifest, list):
        raise ValueError("Manifest JSON must be a list of objects.")

    receipt = process_manifest(manifest, args.receipt, overwrite=args.force)
    summary = {
        k: receipt[k]
        for k in ("elapsed_s", "targets", "removed_gib", "free_delta_gib", "locked_files")
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
