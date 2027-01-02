---
name: windows-junk-sweep
description: "Use when running a multi-slice parallel full-disk Windows junk sweep (大扫除), 4-bucket tiering (delete now / ask / compact / keep), WSL/Docker VHDX compaction, or manifest-gated reparse-safe deletion via bundled scripts/safe_delete.py. Do NOT use for read-only physical storage audits, shadow-storage/WinSxS diagnosis, or single-directory cleanup — use windows-storage-audit instead."
---

# Windows junk sweep

Full-disk junk hunt on Windows: measure every corner in parallel, classify by how expensive the mistake would be, then delete only what a machine-checked gate authorises. Pair with `windows-storage-audit` — that skill supplies the read-only allocation scanner and the cleanup-decision table; this one supplies the fan-out, the tiering, and the delete gate.

## When to Use

- multi-slice parallel full-disk Windows junk sweeps ("clean up this machine", "find and remove junk", "大扫除", reclaiming tens of GB on a Windows volume)
- 4-bucket tiering (`delete now / ask / compact / keep`) across a full Windows disk or prior scan findings
- checking and compacting bloated WSL / Docker `ext4.vhdx` virtual disks
- executing a gated delete manifest with reparse-safe deletion and per-path receipts via bundled [`scripts/safe_delete.py`](scripts/safe_delete.py)

Do NOT use for read-only physical storage audits, volume/shadow-storage/WinSxS diagnosis, or single-directory cleanup — use `windows-storage-audit` instead.

## Establish the answer before scanning

The deliverable is a number the user can act on, in four buckets:

1. **delete now** — caches, temp, logs, spent installers, build artifacts, orphaned app data. Rebuild cost is a re-download or a rebuild.
2. **ask** — models, games, quarantines, old project snapshots, anything whose loss costs hours.
3. **compact** — virtual disks and packfiles. Never delete; shrink.
4. **keep** — running apps, user data, credentials, conversation history.

Report bytes per bucket, not a single "reclaimable" figure. A single figure invites the user to approve a bucket they would have refused.

## Partition, do not exclude

The allocation scanner rejects overlapping roots and any root under a reparse point. Build a **disjoint, explicit** root list covering the whole volume:

- One root per top-level system tree (`C:\Windows`, `C:\Program Files`, `C:\ProgramData`).
- Split `AppData\Local` by first letter when it exceeds ~50 GiB; it is usually the largest user slice.
- Separate `AppData\Roaming`+`LocalLow`, user dot-directories, and user project directories — they need different judgement rules.
- Sweep `C:\` for every top-level directory not already covered: throwaway experiment dirs, quarantine folders, dated snapshots. This is where the biggest wins hide.
- Filter reparse points out of the root list yourself; the scanner refuses them.

Write a manifest of slices, then run all slices concurrently. A 2 TB volume with ~2 M files scans in ~75 s wall clock with 10 parallel processes on NVMe.

## Fan out analysis, not scanning

Ten slices map to ten analysis workers, one each, each writing `findings/<slice>.json` + `.md`. Give every worker the same standalone brief file and point them at it — repeating a long brief per task invites drift and JSON-escaping errors.

Each worker must run these sweeps, not just read the scanner's CSVs:

- age histogram by last-modified bucket, per root
- extension profile for `.tmp .log .dmp .msi .exe .zip .gguf .vhdx .pak`-class files
- zero-byte files and empty directories
- name patterns (`*copy*`, `*-old`, `*-backup`, `*~`, `*.orig`, CJK equivalents)
- duplicate groups among same-size files ≥ 50 MiB, hashed
- coverage gaps from `errors.csv` / `skipped.csv`

Require per candidate: `path, kind, category, bytes, files, last_modified, owner, confidence, risk, safe_action, reason, evidence`. Evidence must name where the number came from. Sort by bytes; aggregate the tail.

## Re-tier everything yourself

Workers are generous with `high confidence`. Recompute the tiers from their JSON with your own rules: a `delete` + `high` row becomes "now" only if its category is in the disposable set **and** the path is not a test harness root containing a model, not a parent of a kept path, and not inside the tool you are running from.

Merge every slice's findings into one list keyed on the case-normalised absolute path before tiering — slices that look disjoint can still describe the same object. Flag any key whose two byte counts differ by more than ~20 %: that is the signature of a worker measuring a parent directory, a brace glob, or a hardlink-deduped subtree, and it is exactly the row a delete gate would otherwise trust.

## Gate the manifest mechanically

Never delete from worker JSON directly. Build an explicit manifest and block it on rules:

- expand `{a,b,c}` alternations and `*` globs into concrete paths — **a brace group with no comma keeps its braces** (it is a literal directory name, e.g. `MyApp.new-{GUID}`)
- drop a path nested inside another kept path; keep the parent only
- block any path that is an ancestor of a keep/ask/compact candidate — deleting `AppData\Roaming\<VendorApp>` because its cache subfolder qualified also deletes `<VendorApp>\cli`
- block the application or agent harness you are running from (e.g., `%LOCALAPPDATA%\<current-harness>`): deleting its `node_modules` mid-session ends the session
- block exact critical roots (`C:\`, `C:\Windows`, `C:\Program Files`, `C:\Users`, `C:\Users\<user>`, `C:\ProgramData`)
- block anything missing or containing a placeholder like `<version>` — workers sometimes emit prose instead of paths

Print the blocked list with reasons. Expect workers to hand you aggregate rows whose "path" is a whole system tree ("empty directories: 28,769" with `path = C:\Windows`); the gate is what stops those.

## Delete without following junctions

`shutil.rmtree` walks into junctions and deletes the target's contents. Always execute approved delete manifests with the bundled [`scripts/safe_delete.py`](scripts/safe_delete.py). **Never** hand-write a bespoke `shutil.rmtree` call or custom recursive deleter when executing a delete manifest.

```powershell
& $auditPython "$skillRoot\scripts\safe_delete.py" "$auditRoot\delete-manifest.json" "$auditRoot\delete-receipt.json"
```

- **Input manifest format**: a JSON array of objects, `[{"path": "C:\\...", "note": "why"}, ...]`.
- **Per-path receipt statuses**: `scripts/safe_delete.py` measures each path before and after deletion and records one outcome per row in `delete-receipt.json`:
  - `removed` — the path is completely gone.
  - `partial` — the path still exists after the pass (for example, locked files skipped without killing their owner, or a zero-byte skeleton surviving on an explicit deny ACL — record these rather than taking ownership, which is a separate and unauthorised operation).
  - `missing` — the path did not exist when deletion ran.
  - `refused` (`refused: <reason>`) — blocked by built-in safety guards before touching disk.
- **Built-in guards and mechanics**: `scripts/safe_delete.py` refuses drive roots, critical Windows roots (`C:\Windows`, `C:\Program Files`, `C:\Program Files (x86)`, `C:\ProgramData`, `C:\Users`, etc.), shallow/relative/empty/placeholder (`<...>`) paths, and user profile roots (`C:\Users\<user>`, `%USERPROFILE%`). It scans with `follow_symlinks=False`, never follows junctions or symlinks (unlinking only the reparse point itself), prefixes Windows paths with `\\?\` for long names, chmods read-only files, tolerates locks, and deletes bottom-up so empty directory skeletons are not left behind. Run a second pass over any `partial` paths only if locks clear.

Snapshot free space before and after the batch, then keep polling. Windows returns space from a mass deletion progressively: free space keeps climbing for minutes afterwards and the first reading understates the result by several GiB. Quote a number only once two consecutive readings agree, and report both the size-based estimate and the converged free-space delta. Expect them to diverge — hardlinks (deleting one link frees nothing), cluster slack, and concurrent writes — and expect the estimate to be the higher of the two.

## Compact only what is actually slack

Before promising a saving, ask the guest how full it is:

```
wsl.exe -d <distro> -u root -- df -h /
```

A 195 GiB `ext4.vhdx` whose guest reports 194 GiB used has nothing to reclaim. `fstrim` on a nearly-full filesystem returns a large "trimmed" number that means nothing — it reports free blocks, and the file only shrinks when the guest holds far less than the file's size.

One-time compaction for existing WSL slack: `fstrim -av` inside the guest → `wsl --shutdown` → elevated `Optimize-VHD -Path <ext4.vhdx> -Mode Full` (Hyper-V) or `diskpart` `compact vdisk`.

Ongoing automatic reclamation (optional — requires explicit user consent because modern WSL 2 warns sparse VHD support carries a data-corruption risk): `wsl --shutdown` → `wsl --manage <distro> --set-sparse true --allow-unsafe`. Sparse mode does not shrink existing slack immediately; it makes future guest deletions shrink the file.

`--set-sparse` fails with `WSL_E_DISTRO_NOT_STOPPED` when anything restarts the distro between the shutdown and the call — Docker Desktop relaunches its distro within seconds. Stop the app first, or expect to retry.

`Optimize-VHD` and `diskpart compact vdisk` both need elevation. On a non-elevated run they fail with a Hyper-V "object not found" error that looks like a missing feature; it is a permission failure.

## Verify before reporting

- Re-walk the largest candidates and compare measured size to the claimed `bytes`; a ratio far from 1.00 means the worker measured a parent, a glob, or a hardlink-deduped subtree.
- Confirm every deleted top-level path is gone and every protected path still exists.
- Confirm the tools you might have broken still run: `git node npm python uv go gh`, and any CLI whose global `node_modules` sat under a deleted cache.
- Check running processes for each candidate before deleting: an "orphan" build directory can be a live virtualenv (`Scripts\python.exe` in the process list) and an "unregistered" app can have a running daemon.
- Report the scan's `partial` flag and the denied paths. A non-elevated scan cannot read `C:\Windows\Temp`, `Prefetch`, `Minidump`, `WindowsApps`, so its total is a floor.

## Pitfalls

- **PowerShell through a POSIX shell**: `$_` and `$_.Size` get expanded by bash before PowerShell sees them. Write a `.ps1` file and run it with `-File`.
- **PowerShell `1GB` is 2^30**, so `/1GB` yields GiB, not GB. Never mix those outputs with byte counts in the same table.
- **Subagent briefs are JSON**: an unescaped `"` inside a goal string breaks the whole `tasks` array. Quote words with `'` or drop the quotes.
- **Hardlink dedup is per scan**, so two slices can both look large when they share inodes. A model blob hardlinked into a toolkit frees zero bytes when deleted from either side; check `links` in `large-files.csv`.
- **`Get-ChildItem -Recurse` is far slower** than a Python `os.scandir` walk for sizing; use Python for anything over ~100 k files.
- **Application data named like a cache**: `.docker\cli-plugins` is links=5–6 into the app; `Package Cache` and `Windows\Installer` are repair sources; `.ssh`, conversation history, and memory databases are never junk.

## Deliver

Persist the whole audit outside any scratch directory that gets pruned: `REPORT.md` (tiered table), `cleanup-plan.json` (all tiers), `delete-manifest.json`, `delete-receipt.json` (per-path outcome), `delete-blocked.json` (what the gate refused and why), plus the raw scans and per-slice findings. A receipt with per-path outcome is what makes the next run cheap and the last run auditable.
