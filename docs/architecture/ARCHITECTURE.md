# Repository Architecture Map

This document captures the current architecture, module boundaries, dependency graph, state ownership, technical stack, and governance history for `oldwinter/skills`.

## 1. Product Purpose & Hard Constraints

`oldwinter/skills` is a **public, Markdown-first, independently installable Agent Skills library** distributed via `npx --yes skills@latest add oldwinter/skills --skill <name>` (with `--full-depth` for nested `obsidian-skills/`).

Non-negotiable product invariants:

1. **Per-skill self-containment**: Installing any single skill copies only that skill's folder. Skills MUST NOT import code from repo-root `scripts/` or unrelated skills, and relative Markdown links inside a published skill MUST stay inside that skill's directory (enforced by `scripts/check-skill-contracts`). The sole intentional multi-skill bundle is the `loop-*` suite (`loop-kit` + `loop-triage-github`, `loop-watch-social`, `loop-nightly-review`), which installs together and shares `../loop-kit/` links and `../loop-kit/scripts/loop_common.py`.
2. **Zero external Python dependencies for repo gates & core skill CLIs**: Python standard library only (`>= 3.9` across repo gates and core skill packages via `from __future__ import annotations`), with optional external runtimes explicitly documented only inside specialized skills (`deck-style-gallery`: Node/`playwright-core`, Pillow, `python-pptx`).
3. **Cross-platform parity (macOS, Linux, Windows)**: LF line endings (`.gitattributes`), explicit UTF-8 / `utf-8-sig` file and subprocess decoding, UTF-8 stdout reconfiguration for CJK-emitting CLIs, and cross-platform process/lock primitives in Python tooling.
4. **Public portability**: No personal machine paths, credentials, private sessions, or hardcoded operator environments in published skills or repo scripts (except the documented `oldwinter-mode` personal persona exception in `AGENTS.md`).
5. **External interface stability**: Preserve `just` recipe names (`check`, `check-all`, `doctor`, `test-skills`, and individual gate recipes), `scripts/{check-readme-map,check-skill-contracts,doctor,run-skill-tests}` CLI contracts, and `npx skills add` discovery/install behavior.

## 2. System Layers & Dependency Graph

```mermaid
flowchart TD
  subgraph RepoGov["Repo Governance Layer (not installed by consumers)"]
    JUST["justfile & .github/workflows/ci.yml"]
    LIB["scripts/skill_repo.py (SSOT)"]
    CRM["scripts/check-readme-map"]
    CSC["scripts/check-skill-contracts"]
    DOC["scripts/doctor"]
    RST["scripts/run-skill-tests"]
    TESTS["scripts/test-*"]
    VERIFY[".claude/skills/verify/"]
  end

  subgraph PubSkills["Published Skills Layer (31 skills — see README.md for live catalog)"]
    MDONLY["16 Standalone Markdown-only skills\n(done, draft, add-just-doctor, agent-harness-repair,\nchange-evidence, nas-archive, oldwinter-mode,\norca-repo-consolidate, orch-claude-pi-codex, swarm-cast,\ntdd-pstack, teach-pstack, visual-design-styles,\nwindows-leftover-cleanup, worktree-cleanup, vault-moc)"]
    STANDALONE["11 Standalone script-bearing skills\n(skills-doctor, agent-autoresearch, ci-speed,\ndisk-cleanup, longform-fiction, deck-style-gallery,\nvisual-change-proof, windows-junk-sweep,\nwindows-storage-audit, canvas-atlas, to-note)"]
    LOOPBUNDLE["Loop Suite (4 skills installed together)\nloop-kit (loop_common.py) ← loop-triage-github / loop-watch-social / loop-nightly-review"]
  end

  JUST --> CRM & CSC & DOC & RST & TESTS
  CRM --> LIB
  CSC --> LIB
  RST --> LIB
  TESTS --> LIB & CRM & CSC & DOC & RST
  VERIFY -. "drives real npx skills add + just" .-> PubSkills
  VERIFY -.-> JUST
  CSC -. "audits contracts, links & ADR-001 bounds" .-> PubSkills
  CRM -. "audits README & obsidian-skills map" .-> PubSkills
  RST -. "discovers & runs */tests" .-> STANDALONE & LOOPBUNDLE
```

**Dependency direction rules**:
- Repo governance (`scripts/`) depends on the published skill tree only via read-only inspection and test execution.
- Published skills NEVER depend on `scripts/` or `.claude/skills/verify/`.
- Within published skills, only `loop-{triage-github,watch-social,nightly-review}` depend on sibling `../loop-kit/` (relative docs links and `loop-triage-github/scripts/watch-prs.py` importing `../loop-kit/scripts/loop_common.py`). All other skills have zero cross-skill runtime or link dependencies.
- Inside `agent-autoresearch/scripts/autoresearch_lib/`, dependencies are strictly acyclic: `common -> git_ops -> state -> {runner, report} -> engine -> relay -> cli`.

## 3. State Ownership Map

| State / Artifact | Authoritative Owner | Scope & Lifecycle | Consumers |
| --- | --- | --- | --- |
| Skill directory tree (`*/SKILL.md`, `obsidian-skills/*/SKILL.md`) | Repository tree | Tracked in git; published via `skills` CLI (nested test fixtures pruned by `discover_skills`) | `scripts/skill_repo.py`, `npx skills add` |
| Invocation policy (`auto` vs `manual`) | `SKILL.md` (unquoted `disable-model-invocation: true`) paired with `agents/openai.yaml` (unquoted boolean `policy.allow_implicit_invocation`) | Enforced by `check-skill-contracts` & cross-checked against `README.md` `### 自动引用` / `### 手动引用` by `check-readme-map` | Claude Code, Codex, human readers |
| Repo skill catalog & statistics | `README.md` (`## Skills`, `## Statistics`) | Enforced against tree by `check-readme-map` | Contributors, consumers |
| Obsidian bundle metadata | `obsidian-skills/AGENTS.md` (`## SKILLS`) | Enforced against `obsidian-skills/*/` by `check-readme-map` | Contributors, agents |
| Local verification runs & proofs | `.scratch/verify-*`, `.scratch/verify-evidence/` | Gitignored, pruned from repo gates | `.claude/skills/verify/` |
| Autoresearch session state | `<target-repo>/.autoresearch/` (`log.jsonl`, `lock`, `patches/`, `relay/`, `report.html`, `summary.md`) | Excluded via target `.git/info/exclude`; mutated exclusively inside `Lock` via `autoresearch_lib/engine.py` | `agent-autoresearch/scripts/autoresearch.py` |
| Loop suite configuration | `<target-repo>/.loop/config.json`, `LESSONS.md`, acceptance rules | Created idempotently by `loopkit.py init`; discovered and normalized via `loop_common.py` | `loopkit.py`, `desk.py`, `watch-prs.py`, tick skills |
| Loop runtime state & Reply Desk | External `<stateDir>/` (`desk/*.json`, `desk/index.html`, `tick-*.lock`, `watch.json`, `watch-seen.json`, cursors) | Strictly outside target repo (refused pre-write by `loopkit.py init`); atomic LF writes & gated locks via `loop_common.py` / `lockfile.py` | `loopkit.py`, `desk.py`, `lockfile.py`, `watch-prs.py` |
| Skills Doctor inventory & live probe cache | In-memory per invocation; raw CLI output in unlinked private temp files | Ephemeral, redacted, stdout-only | `skills-doctor/scripts/doctor.py` |

## 4. Technical Stack Inventory

- **Documentation & Skill Specs**: Markdown (`.md`), strict single-line YAML frontmatter, `agents/openai.yaml` (flat YAML subset with strict unquoted booleans).
- **Repo Tooling & Skill CLIs**: Python 3 (`>= 3.9` repo scripts; stdlib only), Just (`justfile`), GitHub Actions (`.github/workflows/ci.yml` on `ubuntu-latest` + `windows-latest`, all actions SHA-pinned).
- **Specialized Skill Runtime**: Node.js CommonJS (`deck-style-gallery/scripts/render.cjs`, optional `playwright-core`), optional Pillow & `python-pptx` (`deck-style-gallery/scripts/{contact_sheet,build_pptx}.py`).
- **Testing**: Python `unittest` across all 13 script-bearing skill suites (dynamically discovered by `scripts/run-skill-tests`) + pure-Python fixture test suites in `scripts/test-*` (zero bash dependency).

## 5. Governance Convergence Summary

- **Phase 1 (PR #83, `c77d247`, Waves 0–8)**: Established `scripts/skill_repo.py` SSOT, replaced bash fixture wrappers with pure Python, added `scripts/run-skill-tests` and mandatory `scripts/ -> tests/test_*.py` coverage (reaching 9/9 scripted skills tested), modularized `agent-autoresearch` from a 1,927-line monolith into `autoresearch_lib/`, hardened `skills-doctor`/`ci-speed`/`loop-*`/`canvas-atlas`/`to-note`/`deck-style-gallery`/`longform-fiction`, aligned all 21/21 skill invocation descriptions, and implemented owner-approved product decisions **P-01..P-05**.
- **Phase 2 (Waves 9–13)**: Closed second-order governance parser/link holes (strict unquoted booleans, 5 YAML edge cases, CommonMark §4.5 fence & nested/reference link extraction, enforceable ADR-001 per-skill link self-containment, POSIX `CLAUDE.md` symlink enforcement, stderr-only `run-skill-tests` counting), extracted `loop-kit/scripts/loop_common.py` SSOT and closed lockfile/desk/watcher races, extracted `agent-autoresearch/scripts/autoresearch_lib/engine.py` (removing `relay.py`'s callback/fake-`Namespace` coupling and unifying `stop_condition` + locked mutations), and fixed cross-platform/correctness bugs across `skills-doctor`, `ci-speed`, `canvas-atlas`, `deck-style-gallery`, `to-note`, `windows-leftover-cleanup`, `orch-claude-pi-codex`, `vault-moc`, `longform-fiction`, `done`, and `agent-harness-repair`.
