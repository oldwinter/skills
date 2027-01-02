import argparse
import datetime
import glob
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


def escape_du_exclude(value: str) -> str:
    """Escape a path for GNU du --exclude (fnmatch without FNM_NOESCAPE)."""
    # Escape backslashes first, then glob wildcards so literal paths match verbatim.
    return glob.escape(value.replace("\\", "\\\\"))


def compute_rows(sizes: dict[str, int], root: Path, capacity: int) -> list[dict]:
    scope = sizes.get(str(root))
    rows = []
    for path, size in sizes.items():
        item = Path(path)
        parent_size = None if item == root else sizes.get(str(item.parent))
        rows.append({
            "path": path,
            "depth": len(item.relative_to(root).parts),
            "allocated_bytes": size,
            "scope_percent": 100 * size / scope if scope else None,
            "parent_percent": 100 * size / parent_size if parent_size else None,
            "filesystem_capacity_percent": 100 * size / capacity if capacity else None,
        })
    rows.sort(key=lambda row: (row["depth"], -row["allocated_bytes"], row["path"]))
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only, mount-aware Linux directory allocation scan.")
    parser.add_argument("--root", default="/")
    parser.add_argument("--depth", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--output", required=True, help="New private audit directory. Existing paths are refused.")
    args = parser.parse_args(argv)
    if sys.platform != "linux":
        print(
            f"disk-cleanup/scripts/scan.py: unsupported OS ({sys.platform}). "
            "This scanner requires Linux (/proc/self/mountinfo, GNU du, GNU df). "
            "Safe alternatives: on macOS use native APFS-aware df/du/diskutil; "
            "on Windows use windows-storage-audit or windows-junk-sweep.",
            file=sys.stderr,
        )
        return 2
    root = Path(args.root).expanduser().resolve(strict=True)
    output = Path(args.output).expanduser().resolve()
    if not root.is_dir():
        parser.error("--root must be a directory")
    if output == root or output in root.parents:
        parser.error("--output cannot contain the scanned root")
    if not shutil.which("du") or not shutil.which("df"):
        parser.error("GNU du and df are required")
    try:
        mount_text = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
    except FileNotFoundError:
        print(
            "disk-cleanup/scripts/scan.py: /proc/self/mountinfo not found. "
            "This scanner requires Linux (/proc/self/mountinfo, GNU du, GNU df). "
            "Safe alternatives: on macOS use native APFS-aware df/du/diskutil; "
            "on Windows use windows-storage-audit or windows-junk-sweep.",
            file=sys.stderr,
        )
        return 2
    mounts = []
    for line in mount_text.splitlines():
        fields = line.split()
        separator = fields.index("-")
        target = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[4])
        point = Path(target)
        if root in point.parents:
            mounts.append({"path": target, "filesystem": fields[separator + 1], "source": fields[separator + 2]})
    exclusions = sorted({mount["path"] for mount in mounts})
    if root in output.parents:
        exclusions.append(str(output))
    command = ["du", "-x", "-B1", "-0", f"--max-depth={args.depth}"]
    for excluded in exclusions:
        command.append("--exclude=" + escape_du_exclude(excluded))
    command.extend(["--", str(root)])
    if shutil.which("nice"):
        command = ["nice", "-n", "10", *command]
    if shutil.which("ionice"):
        command = ["ionice", "-t", "-c", "3", *command]
    os.umask(0o077)
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    started = datetime.datetime.now(datetime.timezone.utc).isoformat()
    before = os.statvfs(root)
    identity = root.stat()
    (output / "mountinfo.txt").write_text(mount_text, encoding="utf-8")
    (output / "command.json").write_text(json.dumps(command, indent=2) + "\n", encoding="utf-8")
    with (output / "du.nul").open("wb") as stdout, (output / "du.stderr.txt").open("wb") as stderr:
        result = subprocess.run(command, stdout=stdout, stderr=stderr)
    df_command = ["df", "-B1", "--output=source,fstype,size,used,avail,pcent,target", "--", str(root)]
    df = subprocess.run(df_command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    (output / "df.txt").write_bytes(df.stdout)
    (output / "df.stderr.txt").write_bytes(df.stderr)
    after = os.statvfs(root)
    sizes = {}
    parse_errors = []
    for record in (output / "du.nul").read_bytes().split(b"\0"):
        if not record:
            continue
        try:
            raw_size, raw_path = record.split(b"\t", 1)
            path = Path(os.fsdecode(raw_path))
            path.relative_to(root)
            sizes[str(path)] = int(raw_size)
        except (ValueError, TypeError) as error:
            parse_errors.append(str(error))
    scope = sizes.get(str(root))
    capacity = after.f_blocks * after.f_frsize
    rows = compute_rows(sizes, root, capacity)
    complete = result.returncode == 0 and df.returncode == 0 and scope is not None and not parse_errors
    summary = {
        "version": 1,
        "started": started,
        "completed": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "root": str(root),
        "root_device": identity.st_dev,
        "root_inode": identity.st_ino,
        "depth": args.depth,
        "complete": complete,
        "du_returncode": result.returncode,
        "df_returncode": df.returncode,
        "parse_errors": parse_errors,
        "excluded_descendant_mounts": mounts,
        "excluded_paths": exclusions,
        "scope_allocated_bytes": scope,
        "filesystem_capacity_bytes": capacity,
        "filesystem_available_before_bytes": before.f_bavail * before.f_frsize,
        "filesystem_available_after_bytes": after.f_bavail * after.f_frsize,
        "rows": rows,
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    report = [
        "# Directory allocation",
        "",
        f"Root: `{root}`. Coverage: {'complete' if complete else 'INCOMPLETE'}.",
        "GiB = 2^30 bytes. Scope and parent percentages use allocated directory bytes.",
        "Filesystem percentage uses total filesystem capacity, not df utilization.",
        "Parent and child rows overlap. Excluded mounts and the audit output are not counted.",
        "See summary.json for exact bytes, exclusions, errors and timestamps.",
        "",
        "| Directory | GiB | % scope | % parent | % filesystem capacity |",
        "|---|---:|---:|---:|---:|",
    ]
    for row in rows:
        path = row["path"].replace("|", "\\|").replace("\n", "\\n").replace("\r", "\\r")
        percentages = ["n/a" if row[key] is None else f"{row[key]:.2f}" for key in ("scope_percent", "parent_percent", "filesystem_capacity_percent")]
        report.append(f"| {path} | {row['allocated_bytes'] / 2**30:.3f} | " + " | ".join(percentages) + " |")
    (output / "report.md").write_text("\n".join(report) + "\n", encoding="utf-8", errors="backslashreplace")
    print(json.dumps({"complete": complete, "output": str(output), "directory_rows": len(rows)}))
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
