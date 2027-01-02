---
name: orch-claude-pi-codex
description: "Fixed 4-stage Orca pipeline: Claude (architect/commander) → parallel pi workers (implement) → codex (review) → Claude (synthesize). Use strictly for /orch-claude-pi-codex or when the user explicitly requests this Claude→pi→codex→Claude pipeline. For choosing among other harnesses/models, casting custom multi-family teams, or re-casting around unavailable harnesses, use swarm-cast instead."
---

# orch-claude-pi-codex

Strictly for the fixed 4-stage Orca pipeline: **Claude (architect/commander) -> parallel pi workers (implement) -> codex (review) -> Claude (synthesize)** (or explicit `/orch-claude-pi-codex` invocation).

For choosing among other harnesses or models, casting custom multi-family teams, or re-casting around unavailable harnesses, use `swarm-cast` instead. Read [references/paradigms.md](references/paradigms.md) when choosing a different shape within this stack. Read [references/task-specs.md](references/task-specs.md) before writing a spec.

## Preconditions

- Orca is reachable: `orca status` reports `runtimeState: ready`.
- Agents `claude`, `pi`, and `codex` are enabled in Orca (`orca agent installed --json`).
- You are the root coordinator. A dispatched worker must not use this skill.

## 1. Architect

Read the repo's `AGENTS.md` and every file the change touches. Design the execution plan before creating tasks:

- Goal and acceptance criteria.
- Work units: name, owned files, verification command, worktree choice.
- Review focus: the risks codex must check.

Choose `current` when units own disjoint files. Choose `new-child` per unit when they overlap or need isolation.

Completion: every unit has owned files and a verification command; no two units own the same file unless their worktrees are isolated.

## 2. Create the Run, brief, and tasks

```sh
orca orchestration run-create --objective "<goal>" --json
```

Write the brief from Step 1 to `.orca-orch/<run_id>/brief.md` using the returned `<run_id>` (keep `.orca-orch/` untracked via `.git/info/exclude` or `.gitignore` so worker and review commits never stage it, and pass its **absolute path** to workers running in separate child or review worktrees). Then create the tasks:

```sh
orca orchestration task-create --spec "<unit spec>" --task-title "<unit>" --json
orca orchestration task-list --ready --brief
```

Use `--deps '["<task_id>"]'` only for real ordering.

Completion: the brief is saved under `.orca-orch/<run_id>/brief.md`, every unit is a task, and the first ready wave is listed.

## 3. Dispatch pi workers

```sh
orca orchestration worker-start --task <task_id> --worktree current --agent pi --task-title "<unit>" --json
```

For overlapping files: `--worktree new-child --base-branch <current-branch> --name <unit>` (omit `--base-branch` only when branching off the repo's default branch). Start every independent worker, then end your turn. Orca wakes you on `worker_done`.

Completion: every ready task has a dispatch ID and `state: ready`.

## 4. Collect and verify

For each `worker_done`, read the report and check the evidence yourself: files exist, the verification command ran, no out-of-scope edits. Use `worker-read --dispatch <id>` when the report is thin.

A failed report is not a completed task. Retry the same task with `--task <task_id> --retry-of <dispatch_id>`, or stop and report the blocker. Follow a failed start's `next` action; release reclaimable terminals.

Completion: every unit has a verified report or a recorded failure.

## 5. Codex review gate

Start one codex reviewer with a spec that names the actual diff and the acceptance criteria. The reviewer must see the changes: review in the coordinator's worktree when units used `current`; collect child-worktree changes into a review worktree when units used `new-child` (see [references/task-specs.md](references/task-specs.md)).

The review returns findings ranked by severity, each with `file:line` and a concrete failure scenario, plus a verdict: `approve` or `request changes`.

Completion: codex returns a verdict with evidence.

## 6. Fix loop

On `request changes`, dispatch a follow-up fix task to a fresh `pi` worker owning the affected files (or message an existing worker started with `--keep-open`), then re-collect commits if using `new-child` and re-review. Cap the loop at two rounds; at the cap, give the user the open findings.

Completion: codex approves, or the cap is reached and the user has the findings.

## 7. Synthesize

Report per task: outcome, evidence (files, commands, review verdict), open blockers. Keep the brief and the review report as the durable record. Release workers (`orca orchestration worker-release`); remove child worktrees only with the user's confirmation.

Completion: the user has the final report with evidence and blockers.

## Guardrails

- One self-contained spec per worker: target, change, constraints, evidence of done.
- pi implements, codex reviews, Claude decides. The owning pi worker makes every edit the review requests.
- Prefer `current` when files are disjoint; a child worktree costs setup and a merge.
