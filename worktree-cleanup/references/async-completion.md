# Wait for the removal lifecycle, then verify the batch

Some Orca versions acknowledge removal with `removing:true`. Later jobs can delete a merged branch after the directory and Git registration have disappeared. Do not copy the old one-run executor as a general deletion tool.

1. Before any manager removal, snapshot original branch tips and relevant reflog commits. Preserve needed commits under unique run-specific refs outside per-worktree storage. Verify the objects and backup refs, and retain relevant reflog evidence.
2. Issue the removal once through the resolved, version-matched manager. Record its exact response. Do not run hooks unless requested.
3. Observe the manager's documented lifecycle or job state until terminal, with a bounded deadline and explicit failure state. Directory absence alone is insufficient. If no terminal signal is available, retain an uncertain result, stop further mutations and preserve recovery evidence.
4. After manager tasks settle, check the entire batch again. Verify path/registration absence, every original branch tip and protected commit ref, retained identities and outside-scope registrations. Repeat stability checks as supporting evidence, not a substitute for a missing terminal signal.
5. If an exact original branch is missing and restoration is authorized, recreate only the missing ref from its verified protected commit with compare-and-swap against an absent ref. Never overwrite a changed nonmissing ref. Record restoration separately from deletion. Recheck after lifecycle completion. Stop on mismatch.

Git removal, branch preservation and archive verification are independent outcomes. A final verification failure does not authorize another deletion attempt, a broader prune or a forced branch overwrite.

The 2026-10-29 cleanup observed five delayed branch deletions and restored them from pre-created protected refs. This is evidence for the lifecycle gate, not a reusable target count or a universal Orca contract.
