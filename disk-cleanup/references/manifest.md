# Candidate and outcome contract

Keep a private, run-specific manifest. Store authorization scope, snapshot timestamps, a timezone-aware age cutoff and the requested policy once at batch level.

Each candidate record contains:

- Exact logical and canonical path, device and inode.
- Filesystem identity and nested mount exclusions.
- Allocated bytes and the allocation snapshot timestamp.
- All hold reasons and one exclusive category for aggregate counts.
- Evidence of ownership, reproducibility or unique data, and relevant process/runtime checks.
- Proposed action, exact authorized scope, authorization evidence and any archive receipt.
- For Git, repository/admin/common identities, registration, branch, HEAD, source status and history-preservation evidence.
- Fresh pre-action checks, command and exit status.
- Outcome and verification evidence. Use `retained` or `failed` rather than inventing success.

Allowed progress is inventory, decision, fresh check, action, verification and outcome. A changed identity or failed check returns the item to retained state. A command's success does not bypass verification. A missing old directory is not proof that another actor did not recreate it elsewhere.

Do not store permission as a historical boolean reusable across runs. Past approvals, counts and preservation-ref names are not current authorization.

Reuse one allocation snapshot and one scoped process inventory for planning. Refresh critical checks before mutation. Cache decisions only for identical evidence, not just the same path or directory mtime.

Record new items separately. For totals, choose a documented exclusive priority such as used, unique, unknown, disposable, then new. Retain all underlying reasons. Include standalone files or direct-file allocation when reconciling parent sizes. Nested rows overlap.
