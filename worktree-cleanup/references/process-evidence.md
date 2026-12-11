# Distinguish workspace use from leftover references

Collect actual cwd, executable, open descriptors and memory-mapped file references where available. Match canonical paths with path-component boundaries. A command line that mentions a path is a clue, not proof of an open reference.

Do not attribute every descendant to its ancestor workspace, or every sibling to a pinned parent. Resolve the actual nested workspace, runtime task lineage and process owner. Exclude only demonstrable scanner self-references, not a different user's active shell.

On Linux, a complete scan may require elevated `/proc` access. Record unreadable processes, transient exits and permission errors separately. Do not turn "could not inspect" into "unused". Linux evidence collectors are not portable to macOS or Windows.

For each held directory, summarize the actual references:

- PID, owner, start time, parent, state and the matching reference.
- Runtime workspace and terminal identifiers where applicable.
- Interactive agent/shell, compute job, application, residual test backend or unresolved use.

A PPID 1 sleeping test backend can be a residual process, but that classification is not authority to stop it. If the user authorizes stopping an exact process set, verify PID plus start time to avoid PID reuse, stop gracefully first, then refresh the directory's use evidence. Never execute a broad `pkill -f` based on a folder name.

Take one process inventory for initial classification. Immediately refresh references to each exact candidate before deletion. Bound retries for transient exits and retain on unresolved visibility. All checks remain sequential on a live host.
