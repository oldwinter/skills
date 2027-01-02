---
name: swarm-cast
description: 'Cast roles across agent harnesses and run them through Orca. Use for multi-family teams, choosing harnesses/models per role (e.g., Codex for backend, Agy for UI, Grok for research), cross-family independent review, or re-casting around an unavailable harness. For the fixed Claude→pi→codex→Claude pipeline (/orch-claude-pi-codex), use orch-claude-pi-codex instead; for parallel work inside one harness, use subagents or the swarm skill.'
---

# Swarm cast

A swarm is not N copies of one agent. Harnesses differ in tool reach, priors, and what they miss. **Cast** each role to the harness that wins it, keep one writer per artifact, and make the reviewer a different family from the author.

This skill decides *who*. `orchestration` decides *how*: load it before the first dispatch and follow it for specs, worktrees, sends, and wakes. For a fan-out inside one harness, use `swarm` or your own subagents.

## Loop

### 1. Read the bench

Run `magpie ls` (or read each harness's own config and `--version` if `magpie` is not installed; see [`references/bench.md`](references/bench.md)). It prints each installed harness with the model and effort it is wired to right now. That live config is the model truth; no table in this skill outranks it.

The bench is the intersection of installed harnesses and what Orca can launch right now — query Orca live via `orca agent installed --json` (pass `--environment <selector>` for a remote worker server) rather than relying on a static list. A harness outside that intersection is not on the bench, whatever its reputation. On a remote worker server the bench is that server's, not this machine's.

When the user asks what is newest on the market rather than what is wired here, search for it (Grok for X chatter, web for releases), date the answer, and prefer a harness already on the bench unless the user asks to install one.

**Done when** you can write the bench line for every harness in play: `harness → current model / effort → available or missing`, with a named fallback for each missing one.

### 2. Cut roles

Pick the collaboration shape first (see [`references/shapes.md`](references/shapes.md)), then split the work into roles with disjoint ownership. Each artifact — a file set, a doc, a dataset — has exactly one writer. A role that writes nothing (research, review) still owns its report. Usual cuts: research, architecture, backend, UI, verification.

**Done when** every role has one owner-slot, one artifact, and a one-line done predicate; and every handoff between roles names the artifact it passes.

### 3. Cast

Start from the standing slate below (and [`references/bench.md`](references/bench.md)), then apply three rules in order:

- **Reach**: the harness must have the tools the role needs — live X/web for research, a browser/preview loop for UI, repo-wide edit and run for backend.
- **Priors**: match the family to the material, not to the task title.
- **Independence**: the reviewer's family differs from the author's; an artifact's editor and its reviewer are different agents.

Keep each harness's configured model. Pass `--model` (and `--effort` only together with `--model`) only when the user named one, or when the model itself is a declared race variable. To change a harness's model for a role, propose the magpie change and get a yes first: rewiring a harness changes every future run, not just this cast.

**Done when** every role reads `harness → model (config or named) → fallback`, no artifact has two writers, and reviewer independence holds. Show the cast table in the message that starts the workers.

### 4. Dispatch

Follow the `orchestration` skill (external Orca skill). One `worker-start` per role, `--worktree new-child` (pass `--base-branch <ref>` when branching off a non-default branch) for every writer, and a self-contained spec naming the role, its artifact path, its done predicate, and how it receives upstream artifacts (committed branch/ref or shared path). `--agent` comes from the cast. Start every independent worker, then end your turn.

### 5. Integrate

Merge in handoff order and run every done predicate yourself. Send a failed predicate back to the role that owns the artifact, with the evidence. Resolve or record every review finding.

**Done when** every artifact passes its predicate and every finding is fixed or recorded with a reason.

### 6. Report

One table: role → harness/model → artifact → result. Then what changed from the standing slate and why, and any gap a fallback introduced.

## Standing slate

Capability-based default starting point (user overrides and live bench evidence always win):

| Role | Harness | Why |
| --- | --- | --- |
| Architecture, plans, specs | Claude | long-context design; writes specs others can execute |
| Backend implementation | Codex | repo-scale edits, tests, a different family from a Claude architect/reviewer |
| UI implementation | Agy (`antigravity`) | browser/preview loop and visual judgement |
| External research (X, web) | Grok | live X reach |
| Implementation, everything else | Claude | broad tool and skill surface |
| Review, verification | Cross-family (`codex` for Claude/Agy authors; `claude` for Codex authors) | guarantees reviewer independence across model families |

Declared fallbacks — when you use one, name it in the report:

- **Agy missing** → Claude with the UI/design skills, or Cursor.
- **Grok missing or throttled** → Claude with web tools; mark the research as weaker reach.
- **Codex down** → Claude implements, and review moves to Grok or a Claude model at a harder tier; say independence weakened.
- **Two roles, one harness** → still fine when the artifacts are disjoint and review stays outside that family.

## Boundaries

- Fixed Claude → pi → codex → Claude pipeline (`/orch-claude-pi-codex`) → `orch-claude-pi-codex`.
- One harness, many workers → `swarm` or your own subagents; no cast needed.
- One role, one worker → dispatch it through `orchestration` directly.
- Placement, gates, task DAGs, recovery → the matching `orchestration` reference.

## References

- [`references/bench.md`](references/bench.md) — reading the bench, harness map, model policy, refreshing the slate.
- [`references/shapes.md`](references/shapes.md) — partition, pipeline, race, panel; how each shape fixes the cast's edges.
