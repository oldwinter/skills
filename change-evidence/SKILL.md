---
name: change-evidence
description: "Capture lightweight single-path screen-recording or headless/CI trace evidence for non-visual interaction, accessibility, or behavioral bug reproductions where side-by-side before/after comparison panels are not needed (or when explicitly invoked). Do NOT use for general UI/UX, styling, layout, or PR before/after visual comparisons — use visual-change-proof instead."
---

# Change Evidence

## Trigger

Use this skill for lightweight single-path screen-recording or headless/CI trace evidence covering non-visual interaction, accessibility, or behavioral bug reproductions where side-by-side before/after comparison panels are not needed (or when explicitly invoked as `change-evidence`).

Do NOT use this skill for general UI/UX, frontend, styling, layout, responsive, animation, or PR before/after visual comparisons — use `visual-change-proof` instead. Pure backend, data, CLI, infrastructure, documentation, and non-visual refactoring work with no user-facing acceptance path is also outside this skill.

## Completion contract

A task in scope is complete only when the handoff contains:

- a readable recording of the baseline or bug reproduction, with the affected surface and acceptance state visible without zooming or cropping;
- a focused recording of the changed or fixed behavior; and
- the acceptance checks and their results, with paths to the recordings.

If a display, recorder, permission, or usable acceptance surface is unavailable, report that exact blocker and keep the task incomplete. A dry run or a verbal claim is not recording evidence.

## Workflow

1. Define the changed point and acceptance path before editing. Name the user-visible state and interaction. For a bug fix, reproduce and record the failure before changing code.
2. Record a short baseline or reproduction focused on that path. Prefer a recorder already provided by the repository; otherwise use a platform recorder that produces a common video format, and for browser changes a Playwright or Chromium test with video capture counts as a platform recorder. Choose a duration long enough to show the path, usually 20–60 seconds. 🔴 CHECKPOINT (privacy): before recording, close or mask secrets, tokens, private sessions, and unrelated windows; start recording only after this check. Disable audio unless the user explicitly requests narration.
3. Make the requested change while preserving the same entry point and test data where possible.
4. Record the fixed behavior through the same focused path. Keep the affected browser or app state visible so the recording shows the observable acceptance signal.
5. Run the smallest relevant checks after the final edit. Confirm that each recording exists, is non-empty, opens successfully, shows the changed surface, and matches the stated acceptance result.
6. Deliver the evidence in the handoff: changed point, baseline or reproduction path, fixed path, recording paths, and exact checks/results. When the task already has a corresponding issue in scope, attach the recordings or accessible artifact links there; otherwise provide the evidence directly to the user. Do not create a new issue or publish elsewhere solely for this evidence.

## Evidence quality

Keep each recording scoped to the changed point, include enough context to identify the page or test, and show the acceptance state rather than an idle desktop. Record every affected viewport or device class when the change is responsive or platform-specific. When recording fails, report the failure and its cause instead of substituting screenshots or an assertion. For headless or CI-only surfaces, capture the run's own video or trace artifact; when the run produces none, report that blocker instead of substituting screenshots.
