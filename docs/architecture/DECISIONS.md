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

## ADR-006: Reply Desk State-Transition Hardening (Close Bypass Without Breaking Tested Contract)

- **Status**: Accepted (partial; see Pending Product Decision P-02)
- **Context**: `loop-kit/scripts/desk.py` allowed `cmd_stale` on `pending` and `dropped` cards while `CLAIMABLE = ("approved", "stale")` let `claim` transition `stale` directly to `sending`, creating a `pending -> stale -> claim -> sending` bypass of human approval.
- **Decision**: Restrict `cmd_stale` to `("approved", "sending")` (matching the state diagram in `loop-kit/references/send-protocol.md`), immediately closing the unapproved bypass while preserving the currently tested `approved -> stale -> claim` transition until the owner resolves P-02.

---

## Pending Product Decisions (待确认)

Items intentionally NOT unilaterally changed because they involve product semantics, owner-repo policy, or breaking changes to explicitly tested contracts:

| ID | Area | Tension / Options | Recommendation |
| --- | --- | --- | --- |
| **P-01** | `oldwinter-mode/SKILL.md` portability vs `AGENTS.md` | `oldwinter-mode` (restored at `e9a19f5`) intentionally references private `general-tasks` paths, `astra-orchestrator`, `Astra`/`Luna`, `just sync-safe`, and `magpie library`, which conflicts with `AGENTS.md`'s generic-portability wording. | Explicitly document `oldwinter-mode` as a personal-persona skill exception in `AGENTS.md` (or move personal pointers out if meant for external consumers). |
| **P-02** | `loop-kit/scripts/desk.py` `CLAIMABLE = ("approved", "stale")` | `desk.md:135`, `send-protocol.md:190`, and `test_desk.py:299` explicitly allow claiming `stale` cards without re-approval, whereas `desk.py:5-6`, `desk.md:173`, and `send-protocol.md:188-189` state only `approved` cards may be claimed and a human must re-approve `stale` cards. | Restrict `CLAIMABLE` to `("approved",)` so a moved thread always requires human re-approval before sending, and update `test_desk.py:299` + docs to match. |
| **P-03** | `skills-doctor` `undeclared_tool_hints` downgrading `verified` to `unverified` | `skills-doctor/scripts/skills_doctor/cli.py:98-100` downgrades a curated skill from `verified` (exit 0) to `unverified` (exit 3) whenever prose mentions a known tool in inline code not declared in the catalog, while `diagnostic-contract.md:72-74` notes hints have false positives and the strict catalog schema has no `ignored_tool_hints` field. | Add an optional `ignored_tool_hints` list (or keep hints advisory-only for curated profiles) after confirming desired strictness for exit 0. |
| **P-04** | `loop-triage-github/scripts/watch-prs.py` `$LOOP_STATE` vs `.loop/config.json` precedence | `desk.py:105-119` resolves `--state > .loop/config.json > $LOOP_STATE`, while `watch-prs.py:269-287` documents and tests `--state > $LOOP_STATE > .loop/config.json`. Setting `$LOOP_STATE` globally can point the two tools at different directories. | Align `watch-prs.py` to match `desk.py` (repo config beats ambient `$LOOP_STATE`), or make `$LOOP_STATE` win everywhere consistently. (We will inspect `test_watch_prs.py` in Wave 4 and either align safely if no breaking contract or retain under P-04.) |
| **P-05** | `longform-fiction/scripts/count_words.py` default exclusion of `bible.md` / `chapter-contracts.md` | `SKILL.md` places `bible.md` and `chapter-contracts.md` in the project directory alongside manuscript chapters, and `count_words.py <dir>` currently counts all `.md/.markdown/.txt` files. Adding `--exclude` is backwards-compatible; changing default directory scanning to auto-skip `bible.md` / `chapter-contracts.md` changes default output for callers who expect all `.md` files counted. | Add `--exclude` flag immediately in Wave 2 and update `SKILL.md` to show `--exclude` or separate `chapters/` directory; confirm if default auto-skip is desired. |
