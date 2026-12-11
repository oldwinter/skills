# Choose the owner of the space

## Temporary files

Do not run `rm -rf /tmp/*`. Preserve `/tmp` itself, its sticky mode, sockets, lock files, service-private directories, active session files and mountpoints. Hidden entries are not covered by a shell `*`.

Inspect the host's configured temporary-file cleanup policy and the installed tool's help. A policy's configured age and service exclusions are preferable to a guessed age. Otherwise build an exact list of unused regular files or directories under the user's authorized scope. Recheck open references and races before deletion. Never follow a link out of `/tmp`.

## Caches and build outputs

Confirm the application's cache location, owner, reproducibility, regeneration cost and whether a live process uses it. Package-manager stores can be shared by many environments. A directory name is not sufficient evidence.

Prefer the installed application's supported clean or prune command after checking its help and precise effect. Keep virtual environments, model weights, downloaded datasets and expensive compiled engines unless their deletion is actually authorized. A cache under `.config` may hold databases or credentials.

## Logs and agent state

Separate logs and reproducible diagnostics from sessions, missions, conversation history, local memory and SQLite databases. App state is not a cache. Do not remove an active database or its journal/WAL files separately.

For system journals, inspect usage and the configured retention policy before an authorized vacuum. For text logs, use the service's rotation mechanism. Deleting an open file may reclaim no blocks until its writer closes it. Do not truncate logs or restart services without permission.

## Containers and package stores

Inspect the installed runtime's disk usage and its prune semantics. Images, stopped containers, writable layers, named volumes and build cache have different recovery properties. Broad prune commands can erase state and shared layers. Do not prune volumes by default.

For package stores and environment managers, use their own tools. Do not manually remove system package databases or an environment still referenced by a project.

## Large projects, models and experiment data

Rank by bytes and likely benefit, not item count. Separate source, build outputs, downloaded inputs, checkpoints, results and personal notes. Route Git worktrees to the worktree skill. Route selected old data to the NAS skill. A large stale directory with broken metadata is still data.

## When df and du disagree

Keep the allocation measurement scope and timestamp. Inspect open-deleted files, inaccessible directories, descendant mounts, bind mounts, filesystem reservations, sparse files, hardlinks, snapshots and concurrent writes as applicable.

Inspect deleted-open files through a scoped owner-aware tool such as `lsof +L1`, if installed and permitted. Do not turn an inspection result into automatic process termination. A scan with permission errors is incomplete.
