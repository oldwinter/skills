---
name: nas-archive
description: Archive selected local data to a NAS or other mounted archive filesystem with integrity and recovery checks before separately authorized source disposal. Use for old experiment data, checkpoints, abandoned directories, and archive-before-delete workflows.
---

# Archive local data to NAS

Keep the source until a verified, recoverable archive exists. Permission to archive does not authorize source deletion. This skill does not grant permission to stop writers.

## Establish the archive boundary

Resolve source and destination paths. Record the source device/inode, allocated and apparent sizes, selected relative paths and fixed timezone-aware cutoff. A directory's mtime alone does not establish that all contained data is older than a week. Choose and record the relevant time criterion. Treat access times as unreliable.

Verify the destination is the intended mounted filesystem, not an empty local fallback directory. Inspect mount source and filesystem identity, available space, quota limits where applicable and write permission. A different directory on the system disk does not free that disk. Refresh the mount identity before finalization and any source disposal.

Use a unique run-specific destination. Reject overlaps between source and destination, symlink substitutions, unexpected existing archives and nested source mounts. Copy symlinks as links rather than following targets. Identify references to data outside the selected tree.

## Copy without removing source data

Read [copy and verification](references/copy-and-verify.md). Estimate destination needs using apparent bytes and the selected tool's sparse-file behavior, not only `du` allocated bytes.

For active databases or continually changing data, obtain a supported snapshot/export or an authorized quiescent interval. Do not label a live recursive copy consistent.

Copy into a staging directory or partial archive. Do not use `--remove-source-files`, source `--delete`, or a cross-filesystem `mv` as an unverified archive mechanism. A restart may resume the exact staging copy only after revalidating source identity, selection, tool options and destination mount. Never merge into another run's archive.

## Verify recoverability

Verify the full selected content and required metadata using checksums or an equivalent complete comparison. Match the file list, sizes, file types, symlink targets and required permissions. Include empty directories where they matter. Treat missing tools, permission failures, changed sources and checksum errors as incomplete, never a match.

For Git worktrees, account for `.git` pointers to external admin/common storage, alternates, LFS objects and submodule objects. Copying the visible folder alone may not preserve commit history. Keep shared recovery refs or a separately verified self-contained Git backup, plus local-file data.

Prove restoration of representative data into an isolated destination. For a compressed archive, validate its complete contents and metadata against the source, not merely the archive's own checksum. An archive checksum proves later stability, not completeness at creation.

Write a receipt with source selection and identities, time criterion, destination mount identity, tool/options, copy status, complete verification evidence, restore result, timestamps and archive location. Protect manifests containing private paths and hashes.

## Finalize and optionally dispose

Finalize staging only after verification. Atomic rename is available only within one filesystem and is not proof of durable storage. Flush pending writes where supported and use the NAS's durability guarantees. Record limitations rather than inventing them.

If source disposal was separately authorized, recheck source identity, unchanged content, absence of writers, destination mount and successful verification. Dispose only of the exact archived selection. Keep source on any mismatch or unsupported check. Use the owning application or Git manager when required.

Report copied, verified, finalized and source-disposed as separate states. Claim reclaimed space only from a fresh source-filesystem measurement.
