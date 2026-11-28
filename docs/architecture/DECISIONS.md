# Architecture Decision Records (ADRs)

Decisions made during systematic architectural entropy reduction on branch `oldwinter/refactor-architectural-entropy-reduction`.

---

## ADR-001: Preserve Strict Per-Skill Self-Containment

- **Status**: Accepted
- **Context**: `oldwinter/skills` distributes individual skills via `npx skills add oldwinter/skills --skill <name>`, which copies only that skill's directory into a consumer repo.
- **Decision**: Do NOT extract a shared runtime library imported by multiple skills from the repository root. Shared repository governance code lives under `scripts/` and is used strictly by repo checkers, tests, and CI. The sole cross-skill relative dependency remains the documented `loop-*` bundle (`../loop-kit/`).
- **Consequences**: Common patterns across skills (UTF-8 subprocesses, `main(argv=None)`, `utf-8-sig` JSON reads, detached-install tests) are enforced by convention and per-skill tests rather than cross-skill imports.

## ADR-002: Single Source of Truth for Repo Governance (`scripts/skill_repo.py`)

- **Status**: Accepted
- **Context**: `scripts/check-readme-map`, `scripts/check-skill-contracts`, and `justfile` previously duplicated skill discovery, hidden-directory pruning, and test-suite inventories, causing drift and unenforced contracts.
- **Decision**: Introduce `scripts/skill_repo.py` (stdlib-only, Python >= 3.9, zero global mutable state) as the single authority for:
  1. Public file & published skill discovery (`iter_public_files`, `discover_skills`).
  2. Strict `SKILL.md` frontmatter and `agents/openai.yaml` subset parsing.
  3. Markdown prose extraction & case-sensitive relative link resolution across all published `.md` files.
  4. Published skill test-suite discovery (`discover_skill_test_dirs`).
- **Consequences**: `check-readme-map`, `check-skill-contracts`, and `run-skill-tests` stay thin, composable, and testable in-process via pure `check(repo) -> list[str]` functions while preserving their exact CLI entrypoints.

## ADR-003: Replace Bash Fixture Test Wrappers with Pure-Python Fixture Suites

- **Status**: Accepted
- **Context**: `scripts/test-check-readme-map`, `scripts/test-check-skill-contracts`, and `scripts/test-doctor` were bash scripts executing Python checkers via ~35 subprocesses, mutating repo file permissions (`chmod +x`), and introducing a Windows WSL-vs-Git-Bash failure mode.
- **Decision**: Convert all three `scripts/test-*` entrypoints to pure Python (`#!/usr/bin/env python3`) invoked via `python3 scripts/test-*` in `justfile`, preserving exact filenames, `just` recipe names, and `test-*: ok` stdout markers. Keep `scripts/doctor` reporting `bash` (with explicit Windows WSL `System32\bash.exe` warning) because contributor workflows and `.claude/skills/verify/` still use shell recipes.
- **Consequences**: `just check` runs natively on Windows, macOS, and Linux without requiring Git Bash, stops mutating tracked file modes, runs significantly faster, and gains deep fixture coverage.

## ADR-004: Dynamic Skill Test Discovery (`scripts/run-skill-tests`) & Mandatory Test Coverage Gate

- **Status**: Accepted
- **Context**: `justfile` hardcoded 7 `unittest discover` commands; two script-bearing skills (`deck-style-gallery`, `obsidian-skills/to-note`) had zero tests, and `unittest discover` exits `0` silently on an empty or missing directory.
- **Decision**: Add `scripts/run-skill-tests` backed by `scripts/skill_repo.py` to discover every `<skill>/tests` directory automatically, execute each suite with isolated `sys.path`/cwd discipline, and fail hard if any suite runs `0` tests. Once all script-bearing skills ship tests, enforce in `check-skill-contracts` that every skill with a `scripts/` directory ships at least one `tests/test_*.py` file.
- **Consequences**: Adding or retiring a skill requires zero `justfile` edits (Locality of Change), and empty or forgotten test suites can never pass silently.

## ADR-005: Modularize `agent-autoresearch` Following `skills-doctor`'s Internal Package Pattern

- **Status**: Accepted
- **Context**: `agent-autoresearch/scripts/autoresearch.py` grew into a 1,927-line monolith mixing git plumbing, locking, event-sourced state, command runner, SVG/HTML/Markdown reporting, multi-agent relay, and 14 CLI handlers.
- **Decision**: Extract cohesive internal modules under `agent-autoresearch/scripts/autoresearch_lib/` behind the existing `agent-autoresearch/scripts/autoresearch.py` CLI entrypoint (re-exporting public helpers used by tests). Keep smaller single-file skill scripts (`ci_audit.py`, `count_words.py`, `check_canvas.py`, `find_vaults.py`, `deck-style-gallery/scripts/*`) as single files per the Deletion Test.
- **Consequences**: Matches `skills-doctor/scripts/doctor.py` + `skills_doctor/`, remains 100% self-contained on `npx skills add`, and enables fast targeted unit tests alongside git end-to-end tests.

## ADR-006: Reply Desk State-Transition Hardening (Human Re-Approval Required for Stale Cards)

- **Status**: Accepted (completed with P-02 approval)
- **Context**: `loop-kit/scripts/desk.py` previously allowed `cmd_stale` on `pending`/`dropped` cards and allowed `claim` on `stale` cards without human re-approval.
- **Decision**: Restrict `cmd_stale` to `("approved", "sending")` and `CLAIMABLE` to `("approved",)` so a moved thread or failed send (`stale`) must always be re-approved by a human before any tick can `claim` and post it.

---

## Resolved Product Decisions (Approved 2026-11-28)

All five product decisions originally held as `待确认` were approved by the owner and implemented:

| ID | Area | Resolution |
| --- | --- | --- |
| **P-01** | `oldwinter-mode/SKILL.md` portability vs `AGENTS.md` | Documented `oldwinter-mode` in `AGENTS.md` as an explicit personal, user-invoked persona exception referencing the owner's private control-plane workflows without credentials or hardcoded device paths. |
| **P-02** | `loop-kit/scripts/desk.py` `CLAIMABLE` | Restricted `CLAIMABLE` to `("approved",)` so `stale` cards always require human re-approval before `claim`; aligned `desk.md`, `send-protocol.md`, and `test_desk.py`. |
| **P-03** | `skills-doctor` `undeclared_tool_hints` | Added optional validated `ignored_tool_hints` list on skill catalog entries (`catalog.py`, `cli.py`, `catalog.md`) so reviewed prose/example false positives do not downgrade a curated profile from `verified` (exit 0) to `unverified` (exit 3). |
| **P-04** | `watch-prs.py` vs `desk.py` state-dir precedence | Aligned `watch-prs.py` `resolve_state()` with `desk.py`: `--state` > nearest `.loop/config.json` `stateDir` > `$LOOP_STATE`; updated `loop-triage-github/SKILL.md` and `test_watch_prs.py`. |
| **P-05** | `longform-fiction/scripts/count_words.py` planning docs | Directory scans now skip `bible.md` and `chapter-contracts.md` by default (`DEFAULT_DIR_EXCLUDES`), while keeping `--exclude`, adding `--include-planning`, and still counting them if passed explicitly as file arguments; aligned `SKILL.md` and `test_count_words.py`. |
