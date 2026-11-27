# Architectural Governance Progress & Task Pool

Branch: `oldwinter/refactor-architectural-entropy-reduction` (base: `e9a19f5`)

## Baseline Metrics (`e9a19f5`)

- Published skills: **21** (12 model-invoked, 9 user-invoked)
- Script-bearing skills: **9** (`skills-doctor`, `agent-autoresearch`, `ci-speed`, `longform-fiction`, `loop-kit`, `loop-triage-github`, `deck-style-gallery`, `obsidian-skills/canvas-atlas`, `obsidian-skills/to-note`)
- Script-bearing skills with unit tests: **7 / 9** (`deck-style-gallery` and `obsidian-skills/to-note` untested)
- `just doctor`: `5 pass, 0 warn, 0 fail, 2 skip`
- `just check`: PASS (bash fixture scripts + 2 Python checkers)
- `just test-skills`: **175 tests** across 7 hardcoded suites (total ~135s on baseline run; `agent-autoresearch` alone 111.8s)
- Automated gate gaps: README section alignment unchecked, non-`SKILL.md` links unchecked, YAML/frontmatter edge cases unchecked, `scripts/ -> tests/` coverage unchecked, `justfile` test suite list manually maintained.

## Prioritized Governance Task Pool

| Wave | Scope | Status | Commit | Notes |
| --- | --- | --- | --- | --- |
| **Wave 0** | Architecture map, ADRs, Pending Product Decisions, Governance Log (`docs/architecture/`) | `done` | `fdf98af` | Establish authoritative baseline & decision log |
| **Wave 1** | Repo governance SSOT (`scripts/skill_repo.py`), hardened `check-readme-map`/`check-skill-contracts`/`doctor`, dynamic `run-skill-tests`, pure-Python `scripts/test-*`, `justfile`, CI SHA pinning, `obsidian-skills/AGENTS.md`, `.claude/skills/verify/` fixes | `done` | `df101aa` | Closed all repo-level enforceability holes; eliminated bash dependency in `just check` |
| **Wave 2** | `canvas-atlas`, `to-note`, `deck-style-gallery`, `longform-fiction` refactors + new test suites (`to-note`, `deck-style-gallery`) + enable `scripts/ -> tests/` gate | `done` | `7e9ea2a` | Script-bearing test coverage now 9/9 (100%) and enforced by `check-skill-contracts` |
| **Wave 3** | `skills-doctor` (`ProbeConfig`, probe SSOT, boundary validation, Windows/probe fixes) & `ci-speed` (pagination, runner seam, UTF-8/errors, trace fixes, mocked tests) | `done` | `9a42cac` | Eliminated silent pagination truncation, Windows encoding crashes, and CLI/probe coupling |
| **Wave 4** | `loop-kit` (`lockfile.py` BOM & lock races, `desk.py` approval bypass & renderer & batch atomicity, `loopkit.py` bugs/dead code), `loop-triage-github` (`watch-prs.py` UTF-8, `trustedLogins`, multi-context dedupe, atomic writes), `loop-*` doc/template SSOT fixes | `done` | `fafac59` | Closed critical safety/race bugs, BOM drops, and cross-doc contradictions across all 4 loop skills |
| **Wave 5** | `agent-autoresearch` modularization (`scripts/autoresearch_lib/`), critical `norm_path` bypass & `--fresh`/`wait`/Windows/`undo`/`recheck` fixes, fast comprehensive tests | `done` | `5f98d2c` | Broke 1,927L monolith into 7 focused modules (`common`/`git_ops`/`state`/`runner`/`report`/`relay`/`cli`); 32 tests (24.3s vs 111.8s baseline) |
| **Wave 6** | All-skills metadata & description normalization (`AGENTS.md:31`), enforceable manual-description gate, cross-doc SSOT cleanup (`AGENTS.md`, `README.md`, `orch-claude-pi-codex`, `vault-moc`, `to-note`, `windows-leftover-cleanup`, `deck-style-gallery`, `agent-autoresearch`, `longform-fiction`, `skills-doctor`, `verify/frontmatter-silent-skip.md`) | `done` | `a98bee4` | Achieved 21/21 invocation & description contract alignment with automated regression check |
| **Wave 7** | Independent adversarial review of full diff (`e9a19f5..a98bee4`), fixes for all 3 HIGH / 4 MEDIUM / 3 minor findings + regression tests, real consumer-path `npx skills add` end-to-end verification (`.claude/skills/verify/`) | `done` | (this commit) | All 10 review findings fixed & covered by tests; `just check-all` (9/9 suites, 213 tests) & real `skills@1.9.1` installs verified |

## Decision & Verification Log

| Date (UTC) | Wave | Action / Decision | Evidence | Result |
| --- | --- | --- | --- | --- |
| 2026-11-27 | Baseline | Audited all 205 files (4 parallel audits + direct source reads) and ran `just doctor` + `just check-all`. | `e9a19f5`, 175 tests | Baseline green; full inventory captured |
| 2026-11-27 | Wave 0 | Created `ARCHITECTURE.md`, `DECISIONS.md`, and `GOVERNANCE_LOG.md` under `docs/architecture/`. | `fdf98af` | Committed; `just check` + `just doctor` pass |
| 2026-11-27 | Wave 1 | Extracted `scripts/skill_repo.py` SSOT; hardened `check-readme-map`/`check-skill-contracts`/`doctor`; added `scripts/run-skill-tests`; converted `scripts/test-*` to pure Python; pinned `actions/setup-python` SHA; aligned `justfile`, `obsidian-skills/AGENTS.md`, and `.claude/skills/verify/`. | `df101aa` | `just check` + `just doctor` + `run-skill-tests` pass (< 2s) |
| 2026-11-27 | Wave 2 | Refactored `canvas-atlas`, `to-note`, `deck-style-gallery`, `longform-fiction` scripts; added `to-note/tests` and `deck-style-gallery/tests` (reaching 9/9 scripted-skill test coverage); enabled mandatory `scripts/ -> tests/test_*.py` gate in `check-skill-contracts`. | `7e9ea2a` | `just check` + 4/4 suites (20 tests in < 0.8s) pass |
| 2026-11-27 | Wave 3 | Refactored `skills-doctor` (`ProbeConfig`, probe SSOT, boundary validation, redirect/case/stdout fixes, removed internal doc leak) and `ci-speed` (GitHub/GitLab job pagination with page cap, injectable runners, UTF-8/error handling, `build_script`, `None` untraced avg, SKILL.md alignment). | `9a42cac` | `just check` + `skills-doctor` (39) + `ci-speed` (18) pass |
| 2026-11-27 | Wave 4 | Hardened `loop-kit` (`lockfile.py` atomic link+tombstone lock & `utf-8-sig`, `desk.py` closed `pending/dropped -> stale -> claim` bypass, batch atomicity, renderer `verdictLabel`/`fix`/`url`/`#0`, `loopkit.py` branch detection, resolved config, `stateDir` outside repo, `lock --json`, `cron`/`parse_remote` fixes), `watch-prs.py` (UTF-8, config `trustedLogins`, multi-context dedupe, entry validation, atomic writes), and aligned all `loop-*` templates & docs. | `fafac59` | `just check` + `loop-kit` (74) + `loop-triage-github` (30) pass |
| 2026-11-27 | Wave 5 | Modularized `agent-autoresearch/scripts/autoresearch.py` (1,927L -> 31L entrypoint + `scripts/autoresearch_lib/` package); fixed `norm_path` `..` traversal bypass, `--fresh` ordering & unique archive dir, atomic lock + Windows `pid_alive`, `wait` spin & exit propagation, `undo` accounting across chart/HTML/summary, `recheck` side-effect guard, early `--asi` & numeric flag validation, `--rebaseline` limit preservation, monotonic relay numbering, and read-only exclude preservation; expanded and sped up `test_autoresearch.py`. | `5f98d2c` | `just check` + `agent-autoresearch` (32 tests) pass |
| 2026-11-27 | Wave 6 | Normalized all 9 user-invoked descriptions (stripping trigger lists) and added trigger phrasing to `change-evidence`; added `MANUAL_TRIGGER_RE` enforcement to `check-skill-contracts` + fixture test; updated `.claude/skills/verify/features/frontmatter-silent-skip.md` to target `tdd-pstack/SKILL.md`; aligned `AGENTS.md`, `README.md`, `orch-claude-pi-codex`, `vault-moc`, `to-note`, `windows-leftover-cleanup`, `deck-style-gallery`, `agent-autoresearch`, `longform-fiction`, and `skills-doctor` docs to eliminate drift and duplication. | `a98bee4` | `just check` + `just doctor` pass |
| 2026-11-28 | Wave 7 | Ran independent adversarial review across `e9a19f5..a98bee4` and real consumer-path installs via `skills@1.9.1` (`done`, `agent-autoresearch`, `to-note --full-depth`, `frontmatter-silent-skip` fixture, `~/.agents/` untouched). Fixed all 10 findings: unresolved/symlinked Windows case-sensitive link bypass (`skill_repo.py`), `Noto Sans`/`Noto Serif` CJK misclassification (`vendor_fonts.py`, `render.cjs`), explicit empty `trustedLogins: []` fallback (`watch-prs.py`), `loopkit doctor` creating `desk/` on in-repo `stateDir` & missing-`stateDir` fallback (`loopkit.py`), Windows `.ps1` hook execution & LF launcher (`runner.py`), `init --fresh --checks` log separation (`cli.py`), unused `Session` import (`relay.py`), BSD `cp -R` & missing `AGENTS.md`/`LICENSE` in `frontmatter-silent-skip.md`, and `ARCHITECTURE.md` counts/Python 3.9 note. | Wave 7 commit + `.scratch/verify-evidence/20261128-040700/` | `just check-all` (9/9 suites, 213 tests) + consumer installs pass |

## Post-Governance Metrics

- Published skills: **21** (12 model-invoked, 9 user-invoked; 21/21 aligned across `SKILL.md`, `agents/openai.yaml`, and `README.md`)
- Script-bearing skills with unit tests: **9 / 9 (100%)** — dynamically discovered by `scripts/run-skill-tests` and enforced by `scripts/check-skill-contracts`
- `just doctor`: `5 pass, 0 warn, 0 fail, 2 skip` (Windows WSL `bash` warning + `CLAUDE.md` target verification added)
- `just check`: pure-Python (zero bash dependency), enforces README section alignment, strict frontmatter & `openai.yaml`, manual-description trigger stripping, case-sensitive relative links across ALL published `.md` files, personal paths, and mandatory `scripts/ -> tests/test_*.py`
- `just test-skills`: **213 tests** across **9/9 suites** (~18.8s total vs 175 tests across 7 hardcoded suites in ~135s baseline)
- Real consumer verification (`skills@1.9.1`): all 21 published skills discovered under `--full-depth`, isolated installs (`done`, `agent-autoresearch` with standalone `autoresearch_lib/`, `to-note --full-depth`) and `frontmatter-silent-skip` reproduction all verified with zero global `~/.agents/` side effects.
