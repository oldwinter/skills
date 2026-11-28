# Architecture Decision Records (ADRs)

Durable architectural decisions for `oldwinter/skills`.

---

## ADR-001: Preserve Strict Per-Skill Self-Containment

- **Status**: Accepted & Enforced
- **Context**: `oldwinter/skills` distributes individual skills via `npx skills add oldwinter/skills --skill <name>`, which copies only that skill's directory into a consumer repo.
- **Decision**: Do NOT extract a shared runtime library imported by multiple unrelated skills from the repository root. Shared repository governance code lives under `scripts/` and is used strictly by repo checkers, tests, and CI. The sole cross-skill relative dependency remains the documented `loop-*` bundle (`../loop-kit/`).
- **Consequences**: Common patterns across standalone skills (UTF-8 subprocesses, `main(argv=None)`, `utf-8-sig` JSON reads, detached-install tests) stay self-contained per skill. Relative Markdown link confinement per skill is machine-enforced by `scripts/check-skill-contracts` (ADR-009).

## ADR-002: Single Source of Truth for Repo Governance (`scripts/skill_repo.py`)

- **Status**: Accepted
- **Context**: `scripts/check-readme-map`, `scripts/check-skill-contracts`, `scripts/test-*`, and `justfile` previously duplicated skill discovery, hidden-directory pruning, duplicate-name checks, script module loading, and test-suite inventories.
- **Decision**: Maintain `scripts/skill_repo.py` (stdlib-only, Python >= 3.9, zero global mutable state) as the single authority for:
  1. Public file & published skill discovery (`iter_public_files`, `discover_skills` with nested-fixture pruning, `find_duplicate_skill_names`).
  2. Strict `SKILL.md` frontmatter and `agents/openai.yaml` subset parsing (including strict unquoted booleans and validation of extra frontmatter keys).
  3. CommonMark-safe Markdown fence/inline-code stripping and case-sensitive relative link resolution across all published `.md` files.
  4. Published skill test-suite discovery (`discover_skill_test_dirs`) and extensionless governance script loading (`load_script_module`).
- **Consequences**: `check-readme-map`, `check-skill-contracts`, and `run-skill-tests` stay thin, composable, and testable in-process via pure `check(repo) -> list[str]` functions while preserving their exact CLI entrypoints.

## ADR-003: Replace Bash Fixture Test Wrappers with Pure-Python Fixture Suites

- **Status**: Accepted
- **Context**: `scripts/test-check-readme-map`, `scripts/test-check-skill-contracts`, and `scripts/test-doctor` were bash scripts executing Python checkers via ~35 subprocesses, mutating repo file permissions (`chmod +x`), and introducing a Windows WSL-vs-Git-Bash failure mode.
- **Decision**: Convert all three `scripts/test-*` entrypoints to pure Python (`#!/usr/bin/env python3`) invoked via `python3 scripts/test-*` in `justfile`, preserving exact filenames, `just` recipe names, and `test-*: ok` stdout markers. Keep `scripts/doctor` reporting `bash` (short-circuiting Windows WSL `System32\bash.exe` as `WARN` before running `--version`) because contributor workflows and `.claude/skills/verify/` still use shell recipes.
- **Consequences**: `just check` runs natively on Windows, macOS, and Linux without requiring Git Bash, stops mutating tracked file modes, and runs in under a second.

## ADR-004: Dynamic Skill Test Discovery (`scripts/run-skill-tests`) & Mandatory Test Coverage Gate

- **Status**: Accepted & Enforced
- **Context**: `justfile` previously hardcoded 7 `unittest discover` commands; two script-bearing skills (`deck-style-gallery`, `obsidian-skills/to-note`) had zero tests, and `unittest discover` exits `0` silently on an empty or missing directory.
- **Decision**: `scripts/run-skill-tests` (backed by `scripts/skill_repo.py`) dynamically discovers every `<skill>/tests` directory, runs each suite in an isolated subprocess, parses the final `Ran N tests` summary strictly from `stderr` (preventing stdout shadowing), supports `--suite` by skill name or repo-relative path, and fails hard on 0 discovered tests. `check-skill-contracts` enforces that every skill shipping code under `scripts/` also ships at least one `tests/test_*.py` file.
- **Consequences**: Adding or retiring a skill requires zero `justfile` edits (Locality of Change), and empty or forgotten test suites can never pass silently.

## ADR-005: Modularize `agent-autoresearch` Following `skills-doctor`'s Internal Package Pattern

- **Status**: Accepted
- **Context**: `agent-autoresearch/scripts/autoresearch.py` grew into a 1,927-line monolith mixing git plumbing, locking, event-sourced state, command runner, SVG/HTML/Markdown reporting, multi-agent relay, and 14 CLI handlers.
- **Decision**: Extract cohesive internal modules under `agent-autoresearch/scripts/autoresearch_lib/` behind the existing `agent-autoresearch/scripts/autoresearch.py` CLI entrypoint (re-exporting public helpers used by tests). Keep smaller single-file skill scripts (`ci_audit.py`, `count_words.py`, `check_canvas.py`, `find_vaults.py`, `deck-style-gallery/scripts/*`) as single files per the Deletion Test.
- **Consequences**: Matches `skills-doctor/scripts/doctor.py` + `skills_doctor/`, remains 100% self-contained on `npx skills add`, and enables fast targeted unit tests alongside git end-to-end tests.

## ADR-006: Reply Desk State-Transition Hardening (Human Re-Approval Required for Stale Cards & Claim Before Sent)

- **Status**: Accepted & Enforced
- **Context**: `loop-kit/scripts/desk.py` previously allowed `cmd_stale` on `pending`/`dropped` cards, allowed `claim` on `stale` cards without human re-approval, and allowed `cmd_sent` on unclaimed `approved` cards.
- **Decision**: Restrict `STALEABLE` to `("approved", "sending")`, `CLAIMABLE` to `("approved",)`, and `cmd_sent` strictly to `"sending"`, while serializing all card mutations under per-card exclusive locks (`_mutate_card`) and supporting `desk.py stale --draft`/`--draft-file` for rewriting stale drafts cleanly.
- **Consequences**: Every outbound post follows the strict state machine `pending -> approved -> sending -> sent`, and any stale/failed card must return to human re-approval before a tick can claim it.

## ADR-007: Shared Loop Suite Primitives (`loop-kit/scripts/loop_common.py`)

- **Status**: Accepted
- **Context**: `loopkit.py`, `desk.py`, `lockfile.py`, and `loop-triage-github/scripts/watch-prs.py` duplicated atomic JSON/text I/O, `.loop/config.json` discovery and defaults, `stateDir` resolution, and identifier sanitization, causing drift (e.g., silent fallback on corrupt configs, relative `stateDir` resolved against `cwd`, CRLF JSON on Windows, and silent `~/.local/state` locking when config was missing).
- **Decision**: Extract `loop-kit/scripts/loop_common.py` as the single source of truth for the `loop-*` bundle (explicitly permitted by ADR-001), re-exporting `read_json`/`write_json`/`write_text` from `lockfile.py` for compatibility and importing `loop_common` from sibling `../loop-kit/scripts/` in `watch-prs.py`.
- **Consequences**: All four scripts share one strict config/state precedence (`--state > .loop/config.json stateDir (relative to repo root) > $LOOP_STATE`), one atomic LF writer, and one error contract on corrupt config files.

## ADR-008: Typed Domain Engine (`autoresearch_lib/engine.py`) & Canonical Stop Rules

- **Status**: Accepted
- **Context**: After initial modularization (ADR-005), `autoresearch_lib/cli.py` still held 1,027 lines of session orchestration, forcing `relay.py` to accept a `run_trial` callback and construct a fake `argparse.Namespace`, while `state.effective()` and `cli.stop_after_trial()` diverged (dropping `patience` enforcement on `resume`) and several mutating commands lacked `Lock` protection.
- **Decision**: Extract `autoresearch_lib/engine.py` with typed Python functions (`init_session`, `run_trial`, `recheck_best`, `undo_best`, `restore_trial`, `add_note`, `stop_session`, `resume_session`, `measure_once`, `generate_report`) that acquire `Lock` before reading `log.jsonl`; move `detach_trial`/`wait_trial`/`measure_and_guard`/`popen_group_kwargs` to `runner.py` and `format_status`/`format_log` to `report.py`; unify stopping logic into one canonical `state.stop_condition(state, session)`.
- **Consequences**: `cli.py` drops from 1,027 to ~215 lines of thin argument parsing, `relay.py` calls `engine.run_trial(...)` directly with zero callbacks or fake namespaces, and every mutating command enforces locking and branch invariants uniformly.

## ADR-009: Machine-Enforced Per-Skill Markdown Link Self-Containment

- **Status**: Accepted & Enforced
- **Context**: `check_markdown_links` previously checked only that relative links stayed inside the repository root, allowing a standalone skill to link to `../README.md` or another skill — passing CI but breaking when installed standalone via `npx skills add --skill <name>`.
- **Decision**: Enforce in `scripts/skill_repo.py` and `scripts/check-skill-contracts` that relative links inside any published skill stay within that skill's directory, with an explicit allowlist (`CROSS_SKILL_LINK_ALLOWLIST`) strictly for `loop-{triage-github,watch-social,nightly-review} -> loop-kit`.
- **Consequences**: ADR-001's self-containment invariant is now automatically verified on every PR and commit.

---

## Resolved Product Decisions (Approved 2026-11-28)

All five product decisions held during Phase 1 were approved by the owner and landed in `c77d247`:

| ID | Area | Resolution |
| --- | --- | --- |
| **P-01** | `oldwinter-mode/SKILL.md` portability vs `AGENTS.md` | Documented `oldwinter-mode` in `AGENTS.md` as an explicit personal, user-invoked persona exception referencing the owner's private control-plane workflows without credentials or hardcoded device paths. |
| **P-02** | `loop-kit/scripts/desk.py` `CLAIMABLE` | Restricted `CLAIMABLE` to `("approved",)` so `stale` cards always require human re-approval before `claim`; aligned `desk.md`, `send-protocol.md`, and `test_desk.py`. |
| **P-03** | `skills-doctor` `undeclared_tool_hints` | Added optional validated `ignored_tool_hints` list on skill catalog entries (`catalog.py`, `cli.py`, `catalog.md`) so reviewed prose/example false positives do not downgrade a curated profile from `verified` (exit 0) to `unverified` (exit 3). |
| **P-04** | `watch-prs.py` vs `desk.py` state-dir precedence | Aligned `watch-prs.py` `resolve_state()` with `desk.py`: `--state` > nearest `.loop/config.json` `stateDir` > `$LOOP_STATE`; updated `loop-triage-github/SKILL.md` and `test_watch_prs.py`. |
| **P-05** | `longform-fiction/scripts/count_words.py` planning docs | Directory scans now skip `bible.md` and `chapter-contracts.md` by default (`DEFAULT_DIR_EXCLUDES`), while keeping `--exclude`, adding `--include-planning`, and still counting them if passed explicitly as file arguments; aligned `SKILL.md` and `test_count_words.py`. |
