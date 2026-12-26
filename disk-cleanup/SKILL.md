---
name: disk-cleanup
description: "Linux-only system-disk usage inspection (requires /proc/self/mountinfo, GNU du, and GNU df), directory-share reporting, and explicitly scoped cleanup or NAS archiving. Use for Linux disk-full triage, large home directories, caches, and temp files. Not for macOS (use a macOS APFS-aware audit workflow such as macos-storage-audit or native df/du/diskutil) or Windows (use windows-storage-audit or windows-junk-sweep)."
---

# Clean a Linux system disk

Linux-only workflow (requires Linux `/proc/self/mountinfo`, GNU `du`, and GNU `df`). Produce a current allocation report, an actionable candidate list, and verified outcomes. Diagnose first. A request to inspect usage or create a skill does not authorize deletion.

**Other operating systems**: do not run this skill on macOS or Windows (`scripts/scan.py` fails closed with exit code `2` on non-Linux hosts). On macOS, use a macOS APFS-aware audit workflow (e.g., `macos-storage-audit` or native `df`/`du`/`diskutil`); on Windows, use `windows-storage-audit` or `windows-junk-sweep`.

## Scan once, then drill down

1. Record the requested filesystem, exclusions, authorization and fixed age cutoff with timezone. Resolve logical paths and their actual filesystems. A symlink into an SSD is not system-disk data.
2. Run the bundled read-only scanner [`scripts/scan.py`](scripts/scan.py) from this skill's installed directory (resolve `<skill-dir>` from whichever harness loaded this `SKILL.md`) in a fresh private audit directory:

```bash
python3 <skill-dir>/scripts/scan.py --root / --depth 2 --output "$HOME/.audit/disk-scan-$(date +%Y%m%d-%H%M%S)"
```

3. Read `summary.json` and `report.md`. Incomplete scans are not authoritative. Inspect `du.stderr.txt` before proposing a targeted privileged retry. Never hide errors with `2>/dev/null`.
4. Reuse the saved rows for sorting and percentages. Scan an individual large subtree only when deeper detail is requested. Do not rerun recursive `du` for each sibling.
5. Use [system categories](references/system-categories.md) only for the relevant cleanup mode.

The scanner does not follow descendant symlinks. It excludes all descendant mountpoints, including same-device bind mounts, plus its own audit output. It never deletes, kills processes, fetches repositories or writes to NAS. Its JSON records exclusions, command, filesystem statistics and scan coverage. GNU `du`, GNU `df`, Python 3 and Linux mount information are required. Run elevated only when inspection privileges are appropriate. Preserve access to the resulting private audit directory.

## Turn usage into decisions

Record each candidate using the [manifest contract](references/manifest.md). Keep all reasons, plus one exclusive category for totals:

- `used` for active sessions, terminal references, pinned work or OS process references.
- `unique` for local data, uncommitted changes, configurations, databases or ignored files outside a reviewed disposable policy.
- `unknown` for incomplete evidence, missing Git metadata, uncertain ownership, locks or nested mounts.
- `disposable` only for confirmed reproducible data within the user's exact authorized scope.
- `new` for objects created after the inventory. Retain and assess them separately.

These are decisions about data, not a target number of active items. Old or ignored does not mean disposable. Name-based cache rules are hints, not sufficient proof.

For Git or Orca trees, load the `worktree-cleanup` skill. For an archive decision, load the `nas-archive` skill. Do not invent Orca CLI syntax or treat archive permission as source-deletion permission.

## Execute the authorized subset

Refresh identity, scope, mount boundaries and use immediately before each mutation. Require a separate informed decision for unique data. Do not terminate residual jobs to make a directory eligible without permission to stop those jobs.

Use application-owned cleanup mechanisms where available. For databases, services, container stores, package databases and whole temporary directories, read the relevant category reference before acting. Do not implement a universal `rm -rf` loop.

After each bounded operation, record the command, exit status and observed outcome. On timeout or ambiguous asynchronous completion, stop mutations and reconcile state. A retry must not repeat an irreversible operation merely because verification failed.

## Report what changed

Report allocated bytes removed, scope-wide allocation change and observed filesystem available-space change as distinct measurements. State GiB units, the percentage denominator and the measurement window. Nested directory rows overlap and cannot be added together. Concurrent writes, hardlinks, sparse files and open-deleted files can prevent these measurements from matching.

Give every discovered candidate a removed, archived, retained or failed outcome. Preserve concurrent additions. Show retained categories with counts and sizes, the next decision that unblocks them, archive receipts where relevant, and any incomplete checks. Do not call a safe subset the completion of an entire requested sweep.
