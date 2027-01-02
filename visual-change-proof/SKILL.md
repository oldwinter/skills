---
name: visual-change-proof
description: "Default visual verification for UI/UX, Web, desktop/mobile styling, layout, responsive, and PR changes (修改 UI/UX、Web、客户端视觉与布局改动必触发): side-by-side before/after screenshots & MP4s. Use change-evidence only for lightweight single-path repro or CI traces."
---

# Visual Change Proof

Verify every visual, UI, UX, Web, desktop/mobile client, or design change in a real rendered surface—never rely on code reading, typecheck, or jsdom unit tests alone—and deliver matched **Before vs After** screenshots and screen recordings.

## Scope

This skill is the **primary default** for UI/UX, Web, desktop/mobile visual, styling, layout, and responsive changes, as well as PR before/after side-by-side comparison screenshots and MP4 videos (`scripts/compose-comparison.sh`). Trigger whenever a task changes or fixes:
- Web UI, pages, components, styles, themes, typography, spacing, icons, dialogs, tooltips, or animations
- Desktop or mobile client UI (Electron, Tauri, native windows, webviews)
- UX flows, interaction states (hover, focus, disabled, loading, empty, error, offline), or responsive layouts

**Boundary**: Use `change-evidence` only for lightweight single-path bug-repro or headless/CI trace recordings where side-by-side before/after visual comparison panels are not needed. Skip pure backend, CLI, infrastructure, docs-only, or non-visual refactoring tasks.

## Workflow

Follow these five steps in order. Do not declare the task complete until every check in Step 5 passes.

### 1. Define the Visual Acceptance Matrix (before editing)

Write down the concrete visual checklist before changing code:
- **Changed surfaces & states**: every affected view, dialog, tab, hover/focus/click transition, loading/empty/error/offline/404 state.
- **Target viewports**:
  - Web: Desktop (`1280×800` or `1440×900`) **and** Mobile (`375×812`) whenever layout or responsive classes are involved.
  - Desktop / Mobile client: primary window size plus narrow/compact window size if resizable.
- **Observable signals**: exact layout bounds (`scrollWidth === clientWidth`), zero console/page errors, and visible state transitions.

### 2. Capture the Baseline (`before`)

Capture the unmodified baseline through a repeatable, deterministic walkthrough using the same test data/fixtures you will reuse after editing:
- Prefer capturing `before` **before** editing code. If code is already edited (and working tree is clean/committed), capture `before` from the target base commit via an isolated worktree (remove with `git worktree remove <dir>` afterward) or temporary detached checkout (`trap 'git checkout <branch>' EXIT`).
- Record video (`desktop` + `mobile` when applicable) and save matched screenshots for each key state in a directory **outside** the Git working tree (e.g., conversation artifact/scratch directory or `/tmp/<task>-evidence/`).
- Realistic interaction checks during recording:
  - Move the pointer away after clicking buttons/tabs (`page.mouse.move(...)`) to catch sticky `:focus` / `focus-within` tooltips.
  - Scroll the actual scrolling container (`locator.scrollIntoViewIfNeeded()`), not only `window.scrollBy`.
  - Capture `console` errors, `pageerror`, and horizontal overflow (`document.documentElement.scrollWidth <= document.documentElement.clientWidth`).
- Mask or exclude secrets, real credentials, personal tokens, and unrelated windows.

### 3. Implement and Capture the Changed Surface (`after`)

- Implement the fix or feature.
- Re-run the **exact same** walkthrough script, fixture data, viewports, and interaction steps on the changed build to produce matched `after` recordings and screenshots.
- Visually inspect every rendered screenshot directly (using your image-reading tool). Fix any alignment, truncation, overlap, contrast, z-index, or responsive glitches discovered in the real render before proceeding.

### 4. Compose Side-by-Side Comparison Media

Use the bundled helper [`scripts/compose-comparison.sh`](./scripts/compose-comparison.sh) from `<skill-dir>` (requires `ffmpeg` / `ffprobe`) to produce universally playable H.264 `.mp4` videos and side-by-side **BEFORE | AFTER** comparisons:

```bash
# Convert individual raw recordings to universally playable H.264 MP4
<skill-dir>/scripts/compose-comparison.sh mp4 <before.webm> <out-dir>/before-desktop.mp4
<skill-dir>/scripts/compose-comparison.sh mp4 <after.webm> <out-dir>/after-desktop.mp4

# Side-by-side comparison video
<skill-dir>/scripts/compose-comparison.sh video \
  <before.webm> <after.webm> <out-dir>/comparison-desktop.mp4 \
  960 "BEFORE (base)" "AFTER (fix)"

# Side-by-side comparison screenshot panel
<skill-dir>/scripts/compose-comparison.sh image \
  <before.png> <after.png> <out-dir>/panel-01.png \
  960 "BEFORE (base)" "AFTER (fix)"

# Verify every video decodes cleanly and report dimensions/duration
<skill-dir>/scripts/compose-comparison.sh verify <out-dir>/*.mp4
```

Keep raw `before-*.mp4` and `after-*.mp4` alongside `comparison-*.mp4` so reviewers can inspect full-resolution frames as well as synchronized side-by-side motion.

### 5. Verify and Deliver Evidence

Before finishing, confirm every item:
- [ ] All affected viewports (Desktop + Mobile when responsive) were captured and visually inspected.
- [ ] Every `.mp4` exists, is non-empty, and passes `compose-comparison.sh verify` (`ffmpeg -v error -i <file> -f null -`).
- [ ] No new console errors, page errors, React key warnings, or horizontal overflow regressions remain.
- [ ] Repository working tree stays clean of scratch scripts, screenshots, and video artifacts.
- [ ] Final handoff lists:
  1. Each visual/UX difference (Before vs After) and why it matters.
  2. Clickable paths to the side-by-side comparison video(s), raw before/after videos, and comparison screenshot panels (or a structured visual report artifact).
  3. Exact automated checks run (typecheck, lint, unit tests, build) and their results.
  4. When creating or updating a PR, summarize the visual verification findings and viewport metrics in the PR description.

## Capture Tool Selection

| Surface | Preferred Capture Method |
| --- | --- |
| Web app (Vite / Next / SPA) | Playwright Chromium (`context({ recordVideo })` + `page.screenshot`) or `agent-browser` against local dev server + deterministic mock/seed data |
| Electron / Desktop app | Playwright CDP / Electron (`electron` skill) or `orca computer` (`orca-computer-use` skill) + `ffmpeg` screen recording |
| Repository with verification harness | Reuse the project's verification driver/harness when available, keeping the same entry point for before and after |

## Blocker Rule

If a browser binary, display server, recorder, or runnable app surface is genuinely unavailable, report the exact blocker and keep visual verification explicitly marked incomplete—never claim visual verification passed from unit tests or dry runs.
