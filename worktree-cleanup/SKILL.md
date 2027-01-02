---
name: worktree-cleanup
description: Audit and clean unused Git or Orca worktrees while protecting active processes, local data and commit history. Use for stale worktree folders, old Orca workspaces, broken worktree metadata, or cleanup holds caused by Git status and residual processes.
---

# Clean unused worktrees

Remove only the evidenced, authorized subset. A GUI count is not a disk inventory or proof of inactivity. On Linux, use the `disk-cleanup` skill for allocation reporting; on macOS or Windows, use a platform-appropriate audit workflow (`windows-storage-audit` on Windows, or native `df`/`du`/`diskutil` on macOS) while recording the same manifest fields per candidate (exact path, measured size, ownership/use evidence, and exclusive category: `used` / `unique` / `unknown` / `disposable` / `new`).

## Reconcile three inventories

Collect real directories, Git registrations and runtime workspaces separately. Discover repository locations rather than assuming paths from old Orca configuration remain valid. Read Git worktree records with NUL delimiters where supported.

For Orca, load the installed `orca-cli` skill and its version-matched guide. Resolve its executable once. Bare `orca` may be a Linux screen reader.

Collect runtime selection, pinned sessions, live agents, terminals and parent or child workspace relationships. Independently check OS process references. Inactive sidebar state does not rule out a shell, test server or compute job. Sleeping, detached and PPID 1 are not permission to kill a process. See [process evidence](references/process-evidence.md).

Set an absolute age cutoff once. If the user says "unused OR older than a week", record that interpretation. Age never overrides current use or permission boundaries.

## Identify local work before deleting

Check the actual top-level directory, Git admin and common directories, registration, branch, HEAD, locks, submodules and status. Preserve scope and candidate device/inode identities. Hold broken metadata instead of repairing or discarding it as part of cleanup.

Use Git status that includes untracked files, ignored paths and submodules. A plain diff omits untracked files. A clean tracked diff does not prove that ignored configuration, credentials, Terraform state, local memory, database files or checkpoints are recoverable. Treat assume-unchanged and skip-worktree flags as additional uncertainty.

Inspect tracked changes and identify unique paths without dumping secrets. Obtain an informed discard or archive decision. Use the `nas-archive` skill for preservation. Do not classify every directory named `build`, `dist`, `node_modules` or `.venv` as globally disposable.

Before deleting any per-worktree Git storage, preserve commits reachable only through its HEAD reflog or detached HEAD. Submodule objects may live inside worktree-owned Git storage. A shared branch tip alone does not protect those objects.

## Refresh and remove

Create a reviewed exact-path manifest, not a guessed number of trees to leave. Refresh use, source status, scope identity, nested mounts, locks, Git identities and preservation evidence immediately before each removal. Hold changed or uncertain items.

Use the workspace manager for manager-owned trees. Native `git worktree remove` applies only to verified linked trees not owned by a live manager lifecycle. Do not fall back to raw recursive removal or broad `git worktree prune` to bypass locks, invalid metadata or unique data.

Do not delete a main checkout, shared Git directory, outside-scope registered tree or branch merely because the worktree is removed. Native Git and Orca can differ in branch behavior. Follow the [asynchronous completion gate](references/async-completion.md) for manager-owned removals.

## Close the batch

Verify removed path and registration absence, preserved branch tips and recovery refs, retained directory identities, outside-scope registrations and fresh runtime/process state. Preserve new directories and count them as new holds.

Report confirmed removals separately from use, unique-data and invalid-metadata holds. Explain residual process references instead of presenting all holds as actively selected workspaces. Keep the manifest, recovery evidence and final verification result with the audit.
