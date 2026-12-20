# Swarm shapes

Pick the shape before casting. The shape fixes the edges — which artifact moves between roles — and the edges fix which roles may share a harness.

## Partition

Disjoint slices in parallel; one integrator merges.

- **Cast**: each slice to the harness that owns its material. Same kind of slice → same harness, so style holds across the partition.
- **Edges**: none between workers. Each writer gets its own worktree.
- **Failure mode**: interface drift. Give every slice the same interface artifact — types, schema, API contract — before fan-out.
- **Done**: every slice merged and its predicate green on the integrated tree.

## Pipeline

Ordered handoffs: research → architecture → implementation → review.

- **Cast**: each stage to its strongest harness. The artifact of one stage is the spec of the next.
- **Edges**: explicit artifact paths. A worker reads the artifact file; the terminal stays private to its owner.
- **Failure mode**: a spec the implementer cannot execute. Make each spec name acceptance checks the implementer can run.
- **Done**: the last stage's predicate green on the integrated artifact.

## Race

Same brief, N harnesses, one declared winner.

- **Cast**: vary the harness, or the model, as the declared variable; keep briefs and inputs identical.
- **Edges**: each arm writes its own worktree or output directory.
- **Failure mode**: judging by self-report. Compare artifacts.
- **Done**: the rule declared up front — first pass, best-of, or rank all — applied, with the winner named.

## Panel

One artifact, several independent reviewers.

- **Cast**: reviewers from different families. Each gets the artifact and the done predicate, not the author's reasoning.
- **Edges**: the artifact in, a findings report out; no reviewer edits the artifact.
- **Failure mode**: averaging disagreement. Surface it.
- **Done**: every finding fixed or recorded with a reason; disagreements visible in the report.

## Mixing

A run can nest shapes: a pipeline whose implementation stage is a partition, closed by a panel. Declare the nesting in the cast table, one row per owner; a shape that needs a role the table lacks means the cast is not finished.
