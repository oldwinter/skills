---
name: draft
description: "Checkpoint the current work as a rebased draft PR or MR with lightweight validation, clean commits, and linked or created tracking issues."
disable-model-invocation: true
---

# Draft

Publish the current work as a clean, rebased draft PR/MR without merging or waiting on remote CI. Manual invocation is explicit authorization to commit, rebase your feature branch onto the default branch, push (using `--force-with-lease` on your own already-pushed feature branch after a rebase), create or update a draft PR/MR, and create or link directly related issues. It does not authorize merging, marking a draft ready for review, bare `--force` pushes, rewriting the default branch or branches containing other authors' commits, protection bypasses, unrelated edits, or other external writes.

Treat user arguments as optional scope, issue references, title or goal hints, or validation overrides. Otherwise infer scope from the current conversation and repository evidence.

## Process

1. **Establish the draft contract.** Resolve the git root, target remote (`TARGET_REMOTE`, selecting the intended remote when multiple exist) and forge (`gh` for GitHub, `glab` for GitLab), then run `git fetch "$TARGET_REMOTE"` first. Resolve the active authenticated forge account, forge default branch (`DEFAULT_BRANCH`, used consistently below), current branch and upstream, worktree layout, dirty state, and any PR/MR for the branch in any state (draft, open, merged, or closed). Read repository contribution docs, `docs/agents/issue-tracker.md` (when present), PR templates, and issue templates so branch naming, commit style, issue tracker, and repository language conventions match. Define the intended change set from the current task and preserve unrelated edits unstaged; if intended and unrelated edits overlap in ways that cannot be separated safely, ask one precise question before any external write. When the current branch already has a merged or closed PR/MR, carry new work onto a fresh branch from refreshed `$TARGET_REMOTE/$DEFAULT_BRANCH`. If there are neither intended uncommitted edits nor commits ahead of `$TARGET_REMOTE/$DEFAULT_BRANCH`, stop and report instead of opening an empty draft PR/MR.

   Completion criterion: the forge, target remote and repo, account, resolved `DEFAULT_BRANCH`, intended paths, unrelated paths, existing PR/MR state, and repository template/tracker conventions are accounted for.

2. **Commit and rebase onto `DEFAULT_BRANCH`.** Inspect the full intended diff for accidental secrets, local env files, or unintended artifacts before staging. When on `DEFAULT_BRANCH` or detached HEAD, create a dedicated feature branch matching the repository's naming convention (for example `<user>/<short-slug>` or `<type>/<short-slug>`). In a checkout shared with other sessions (such as the main checkout on `DEFAULT_BRANCH`), apply the intended diff in a new `git worktree` created from `$TARGET_REMOTE/$DEFAULT_BRANCH` and commit there, leaving the shared checkout's branch and unrelated edits intact. Follow recent commit-message style and split independent concerns into clean commits. Stage only the intended paths, inspect the staged diff, and commit. Unless the repository explicitly documents a merge-only policy or the branch contains other authors' shared commits, rebase the branch onto `$TARGET_REMOTE/$DEFAULT_BRANCH` (`git rebase "$TARGET_REMOTE/$DEFAULT_BRANCH"`) to keep linear history and surface conflicts early (preserving unrelated local edits untouched). Resolve straightforward conflicts cleanly, regenerating generated, lock, or contract files rather than hand-patching them; if a conflict requires a product or design decision outside the task scope, run `git rebase --abort` and stop with the exact conflicting files.

   Completion criterion: every intended change is cleanly committed on a dedicated feature branch rebased onto the latest `$TARGET_REMOTE/$DEFAULT_BRANCH` (or the exact conflict/policy exception is recorded), with no secrets staged and unrelated edits untouched.

3. **Validate lightly and push.** On the rebased tip, run the narrowest fast checks relevant to the touched surface (for example typecheck, changed-file lint/format, focused unit tests, or contract verification), skipping heavy integration, E2E, or container suites unless explicitly requested. Fix straightforward regressions introduced by the change or rebase (formatting, lint, obvious compile errors) and update the commit cleanly. Do not block publishing a draft PR/MR on intentional WIP gaps, failing checks that require further feature work, or unavailable local infrastructure; record every check command with its actual outcome (`pass`, `fail` with exact summary, or `not run` with reason). Push with upstream tracking (`git push -u "$TARGET_REMOTE" HEAD`). When rebasing rewrote commits on your own already-pushed feature branch, confirm the remote tip contains no unintegrated commits from others and push with `git push --force-with-lease "$TARGET_REMOTE" HEAD`. If Step 2 used a separate worktree from a shared checkout, restore only the intended paths in the shared checkout now that the branch is pushed. Continue iterating on the feature branch (in the new worktree when one was created).

   Completion criterion: every intended change is in a remote-reachable commit on the feature branch, and every fast check has an accurate recorded status.

4. **Reconcile or create related issues.** Follow `docs/agents/issue-tracker.md` when present; otherwise use the target repository's forge issue tracker. If user arguments, the branch name, or commit messages name an issue, verify it on the tracker. Otherwise search open issues broadly by affected area, symptom, or feature (not limited to self-assigned) and judge relevance by shared behavior, root cause, and scope rather than keyword overlap.

   - **Strong match fully covered by this PR/MR:** add the tracker's closing reference (`Closes #N` / `Fixes #N`) so the issue links now and closes automatically on eventual merge.
   - **Strong match partially covered or broader (such as an umbrella issue):** add a non-closing reference (`Refs #N` / `Part of #N`).
   - **No matching open issue:** create a new issue when the work represents an independent feature, bug, or multi-step effort worth tracking publicly. Follow repository issue templates and language conventions, check existing labels before applying any (never invent labels), keep content public-safe (no secrets or private local paths), and link it from the draft PR/MR. Skip issue creation for small fixes, routine cleanup, or throwaway spikes with no independent tracking value.

   Completion criterion: record one evidence-backed outcome: closing link to an existing issue, non-closing link to an existing issue, newly created and linked tracking issue, or deliberate skip with reason.

5. **Create or update the draft PR/MR.**
   - With no open PR/MR for the branch, create a draft PR/MR targeting `DEFAULT_BRANCH` (`gh pr create --draft --base "$DEFAULT_BRANCH"` or `glab mr create --draft --target-branch "$DEFAULT_BRANCH"`).
   - With an existing open draft PR/MR, update its title and body to match the latest commits, rebase state, verification status, and issue links while keeping it in draft state.
   - With an existing open ready-for-review PR/MR, update its commits and body as needed and keep its ready state unless the user explicitly asked to convert it to draft.

   Derive the title and body from the actual commits and diff, filling the repository's PR template when present. Include: (a) a concise summary of what changed and why, (b) current WIP state and remaining work before ready-for-review, (c) honest verification status (commands run, exact pass/fail/not-run outcomes, leaving unrun or failed checklist boxes unchecked), (d) the issue link, and (e) residual risks or parallel-branch dependencies. Do not watch remote CI and do not merge.

   Completion criterion: one remote PR/MR accurately represents the pushed, rebased branch in draft state (or explicitly preserved ready state) with truthful WIP, verification, and issue links.

## Final Report

Open with the delivery state reached (`draft PR/MR created`, `draft PR/MR updated`, `ready PR/MR updated`, or stopped early with exact reason). Then report: branch name (and worktree path when created), rebase base (`$TARGET_REMOTE/$DEFAULT_BRANCH` SHA) and commit hash(es), PR/MR URL and state, issue action (linked, created, or skipped with reason) and URL, lightweight verification commands and outcomes, remaining WIP items, and any untouched local changes or blockers.
