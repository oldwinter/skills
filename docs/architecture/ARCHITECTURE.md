# Repository Architecture Map

This document captures the ideal-state architecture, module boundaries, dependency graph, state ownership, technical stack, and audited entropy inventory for `oldwinter/skills`.

## 1. Product Purpose & Hard Constraints

`oldwinter/skills` is a **public, Markdown-first, independently installable Agent Skills library** distributed via `npx --yes skills@latest add oldwinter/skills --skill <name>` (with `--full-depth` for nested `obsidian-skills/`).

Non-negotiable product invariants:

1. **Per-skill self-containment**: Installing any single skill copies only that skill's folder. Skills MUST NOT import code from repo-root `scripts/` or unrelated skills. The sole intentional multi-skill bundle is the `loop-*` suite (`loop-kit` + `loop-triage-github`, `loop-watch-social`, `loop-nightly-review`), which installs together and uses `../loop-kit/` relative links.
2. **Zero external Python dependencies for repo gates & core skill CLIs**: Python standard library only (`>= 3.9` for repo gates, `>= 3.10` for skill packages that use PEP 604 runtime types where needed), with optional external runtimes explicitly documented only inside specialized skills (`deck-style-gallery`: Node/`playwright-core`, Pillow, `python-pptx`).
3. **Cross-platform parity (macOS, Linux, Windows)**: LF line endings (`.gitattributes`), explicit UTF-8 / `utf-8-sig` file and subprocess decoding, no POSIX-only lock or shell assumptions in Python tooling.
4. **Public portability**: No personal machine paths, credentials, private sessions, or hardcoded operator environments in published skills or repo scripts.
5. **External interface stability**: Preserve `just` recipe names (`check`, `check-all`, `doctor`, `test-skills`, and individual gate recipes), `scripts/{check-readme-map,check-skill-contracts,doctor}` CLI contracts, and `npx skills add` discovery/install behavior.

## 2. System Layers & Dependency Graph

```mermaid
flowchart TD
  subgraph RepoGov["Repo Governance Layer (not installed by consumers)"]
    JUST["justfile & .github/workflows/ci.yml"]
    LIB["scripts/skill_repo.py (Target SSOT)"]
    CRM["scripts/check-readme-map"]
    CSC["scripts/check-skill-contracts"]
    DOC["scripts/doctor"]
    RST["scripts/run-skill-tests (Target)"]
    TESTS["scripts/test-*"]
    VERIFY[".claude/skills/verify/"]
  end

  subgraph PubSkills["Published Skills Layer (21 skills — independently installable)"]
    MDONLY["12 Markdown-only skills\n(done, add-just-doctor, agent-harness-repair,\nchange-evidence, oldwinter-mode, orch-claude-pi-codex,\ntdd-pstack, teach-pstack, windows-leftover-cleanup,\nvault-moc, loop-watch-social, loop-nightly-review)"]
    STANDALONE["7 Standalone script-bearing skills\n(skills-doctor, agent-autoresearch, ci-speed,\nlongform-fiction, deck-style-gallery,\ncanvas-atlas, to-note)"]
    LOOPBUNDLE["Loop Suite (4 skills installed together)\nloop-kit ← loop-triage-github / loop-watch-social / loop-nightly-review"]
  end

  JUST --> CRM & CSC & DOC & RST & TESTS
  CRM --> LIB
  CSC --> LIB
  RST --> LIB
  TESTS --> CRM & CSC & DOC
  VERIFY -. "drives real npx skills add + just" .-> PubSkills
  VERIFY -.-> JUST
  CSC -. "audits contracts & links" .-> PubSkills
  CRM -. "audits README & obsidian-skills map" .-> PubSkills
  RST -. "discovers & runs */tests" .-> STANDALONE & LOOPBUNDLE
```

**Dependency direction rule**:
- Repo governance (`scripts/`) depends on the published skill tree only via read-only inspection and test execution.
- Published skills NEVER depend on `scripts/` or `.claude/skills/verify/`.
- Within published skills, only `loop-{triage-github,watch-social,nightly-review}` reference sibling `../loop-kit/`. All other skills have zero cross-skill runtime dependencies.

## 3. State Ownership Map

| State / Artifact | Authoritative Owner | Scope & Lifecycle | Consumers |
| --- | --- | --- | --- |
| Skill directory tree (`*/SKILL.md`, `obsidian-skills/*/SKILL.md`) | Repository tree | Tracked in git; published via `skills` CLI | `scripts/skill_repo.py`, `npx skills add` |
| Invocation policy (`auto` vs `manual`) | `SKILL.md` (`disable-model-invocation`) paired with `agents/openai.yaml` (`policy.allow_implicit_invocation`) | Enforced by `check-skill-contracts` & cross-checked against `README.md` sections by `check-readme-map` | Claude Code, Codex, human readers |
| Repo skill catalog & statistics | `README.md` (`## Skills`, `## Statistics`) | Enforced against tree by `check-readme-map` | Contributors, consumers |
| Obsidian bundle metadata | `obsidian-skills/AGENTS.md` | Enforced against `obsidian-skills/*/` by `check-readme-map` | Contributors, agents |
| Local verification runs & proofs | `.scratch/verify-*`, `.scratch/verify-evidence/` | Gitignored, pruned from repo gates | `.claude/skills/verify/` |
| Autoresearch session state | `<target-repo>/.autoresearch/` (`log.jsonl`, `lock`, `patches/`, `relay/`, `report.html`, `summary.md`) | Excluded via target `.git/info/exclude` | `agent-autoresearch/scripts/autoresearch.py` |
| Loop suite configuration | `<target-repo>/.loop/config.json`, `LESSONS.md`, acceptance rules | Created idempotently by `loopkit.py init` | `loopkit.py`, `desk.py`, `watch-prs.py`, tick skills |
| Loop runtime state & Reply Desk | External `<stateDir>/` (`desk/*.json`, `desk/index.html`, `tick-*.lock`, `watch.json`, `watch-seen.json`, cursors) | Strictly outside target repo; atomic temp-file writes | `loopkit.py`, `desk.py`, `lockfile.py`, `watch-prs.py` |
| Skills Doctor inventory & live probe cache | In-memory per invocation; raw CLI output in unlinked private temp files | Ephemeral, redacted, stdout-only | `skills-doctor/scripts/doctor.py` |

## 4. Technical Stack Inventory

- **Documentation & Skill Specs**: Markdown (`.md`), YAML frontmatter, `agents/openai.yaml` (flat YAML subset).
- **Repo Tooling & Skill CLIs**: Python 3 (`>= 3.9` repo scripts; stdlib only), Just (`justfile`), GitHub Actions (`.github/workflows/ci.yml` on `ubuntu-latest` + `windows-latest`).
- **Specialized Skill Runtime**: Node.js CommonJS (`deck-style-gallery/scripts/render.cjs`, optional `playwright-core`), optional Pillow & `python-pptx` (`deck-style-gallery/scripts/{contact_sheet,build_pptx}.py`).
- **Testing**: Python `unittest` across skill suites + pure-Python fixture test suites in `scripts/test-*` (migrated from bash to eliminate Windows WSL-vs-Git-Bash coupling).

## 5. Audited Entropy, Redundancy & Drift Inventory (Baseline `e9a19f5`)

### 5.1 Repo Governance & CI
- **Duplicated skill/file traversal**: `check-readme-map` and `check-skill-contracts` each re-implemented `os.walk` + hidden pruning independently.
- **Unenforced invariants**:
  - `check-readme-map` did not verify `自动引用` vs `手动引用` section placement, duplicate README entries, duplicate skill names, or `obsidian-skills/AGENTS.md`.
  - `check-skill-contracts` used module-global `FAILURES`, checked relative links only in `SKILL.md` (ignoring 16+ links in `references/`, `README.md`, `AGENTS.md`, `NOTICE.md`), missed case-sensitivity & code-fence depth, had frontmatter & `openai.yaml` parser holes, and did not require `tests/` for `scripts/`-bearing skills.
  - `justfile` hardcoded 7 `unittest discover` lines with a silent `Ran 0 tests` hazard and omitted `doctor` from `check-all`.
  - `scripts/test-*` were bash scripts (`test-check-readme-map` even ran `chmod +x` on a tracked file), creating the repo's Windows bash hazard.
  - `scripts/doctor` hardcoded `ROOT`, did not validate `CLAUDE.md` symlink target `AGENTS.md`, and passed WSL `System32\bash.exe` without warning.
  - `.github/workflows/ci.yml` pinned `actions/checkout` and `setup-just` by SHA but left `actions/setup-python@v5` tag-pinned.
  - `.claude/skills/verify/features/` asserted `Ran N tests` on stdout (`test-skills.txt`) though `unittest` writes to stderr, and kept stale `--full-depth` in `install-one-skill.md`.

### 5.2 Skill Script Architecture & Correctness
- **`agent-autoresearch`**: 1,927-line monolith (`scripts/autoresearch.py`) with `norm_path` `..` traversal bypass on `--protect`/`--scope`, `cmd_init --fresh` lock/archive ordering hazard, `cmd_wait` `pid=0` spin & dropped exit codes, Windows lock/relay/hook/encoding bugs, `undo` accounting drift in charts/HTML/counts, `cmd_recheck` missing side-effect check, late `parse_asi`, unvalidated numeric flags, broken Windows `FAKE_AGENT`, and 34–112s test runtime.
- **`loop-kit` & `loop-triage-github`**: `lockfile.py` missing `utf-8-sig` (breaking `desk.md` BOM contract) and empty-lock creation / stale-takeover race; `desk.py` allowing `pending`/`dropped -> stale -> claim` bypass, non-atomic batch `put`, ignored `verdictLabel`/`fix`/`url` in `render`, `#0` rendering bug, dead imports/constants; `loopkit.py` dead `current_branch()` detection, raw `cmd_config`, ignored `lock --json`, `cron_for_interval` invalid outputs, `parse_remote` Windows path bug, incomplete `doctor` checks; `watch-prs.py` missing UTF-8 subprocess decoding, ignored `.loop/config.json` `trustedLogins`, multi-context dedupe collision, unvalidated `watch.json` entries, non-atomic temp overwrite.
- **`skills-doctor`**: `Probes` coupled to `argparse.Namespace`, probe/family definitions duplicated across 3 files, `catalog_mode` bolted on outside `diagnose()`, unresolved `root` in `discover_skills`/`load_catalog`, Windows backslash paths in `tool_mentions`, unvalidated `--aws-profile`/`--kube-context`/`--namespace`, hardcoded `kubectl --request-timeout=5s`, `failed()` ignoring stdout JSON errors, case-sensitive GitLab host comparison, internal `FeiLian helper` doc leak.
- **`ci-speed`**: missing pagination for GitHub/GitLab job APIs, Windows UTF-8 subprocess & timeout/error gaps, uninjected runners blocking `collate`/`collate_gitlab` testing, dead `work_end` & unused fields, `build_script` trace omission, false `0.0` for `--trace-samples 0`, Python 3.11-only `dt.UTC` in tests, `SKILL.md` ranking formula mismatch.
- **`obsidian-skills/canvas-atlas`**: top-level script with no functions (causing slow subprocess-only tests), `[[...]]` matched inside code spans/blocks, empty `file: ""` & dotted extensionless wikilink bugs, unguarded Windows `OSError`, OS-native cycle path separator, missing `utf-8-sig`, examples not exercised by tests.
- **`obsidian-skills/to-note`**: zero tests, import-time `HOME` global, empty env var (`XDG_CONFIG_HOME`/`APPDATA`) bug, unguarded malformed `obsidian.json` & iCloud `PermissionError`/`OSError`, per-registry instead of cross-registry sorting.
- **`deck-style-gallery`**: zero tests, `render.cjs` Windows broken `'file://' + path` & HTML-overwrite hazard & small-caps `* SC` misclassification, `vendor_fonts.py` missing UTF-8 & CWD-relative `fonts/` bug & non-atomic caching, `contact_sheet.py`/`build_pptx.py` arg/FD/EMU issues.
- **`longform-fiction`**: `count_words.py` missing `argv`, `SKIP_DIRS` ancestor bug & unpruned `rglob`, `TOTAL` column width misalignment, overlapping path double-count, `bible.md`/`chapter-contracts.md` counting hazard, Windows UTF-8 stdout hazard.

### 5.3 Skill Metadata & Documentation Contracts
- **10/21 skills violate `AGENTS.md` description contract**: all 9 user-invoked skills carry trigger or `Manual invocation only: use when...` clauses; 1 model-invoked skill (`change-evidence`) omits trigger wording from `description:`.
- **Cross-doc contradictions**: `loop-kit` config table & `windowDays` duplicated and drifted across 3+ docs; `loop-kit/templates/agents-block.md` says "Four agent loops" above a 3-loop table; `harnesses.md` uses stale `/triage-github` slash commands and broken cron/WinTask snippets; `loop-triage-github` broken `d.datetime.timezone.utc` & `None[:10]` one-liners; `obsidian-skills/AGENTS.md` claims only `canvas-atlas` ships Python; `vault-moc` checkpoint contradiction; `windows-leftover-cleanup` duplicate `MuiCache` row; unlinked backticked `references/` in `orch-claude-pi-codex`.
