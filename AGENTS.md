# AGENTS.md

Public, Markdown-first skills library. `CLAUDE.md` is a symlink to this file.

This repo owns reusable Skill implementations only. Device inventory, consumer enablement and routing, automations, personal memory, and install evidence belong to private `oldwinter/general-tasks`; machine and harness config belongs to private `oldwinter/dotfiles`.

## Layout

- A skill is a directory named by its identifier (hyphen-case) with a required `SKILL.md` and optional `references/`, `rules/`, `scripts/`, `templates/`, `agents/` (harness metadata), `tests/`, `examples/`; forked skills also carry `LICENSE` and `NOTICE.md`.
- Skills live at the repo root, except Obsidian ones under `obsidian-skills/`. Only skills in use stay on `main`; third-party skills are installed from their upstream, not copied here.
- Retired skills are removed from `main` rather than kept in an archive tag or README archive section.
- Adding, removing, or renaming a skill means updating the README list; `just check` enforces it.

## Skill rules

- Keep every skill usable outside this owner's machines: no credentials, private sessions, personal memory, private hostnames, or hardcoded device paths; use placeholders or public interfaces in examples. Exception: `oldwinter-mode` is an intentionally personal, user-invoked persona skill that references the owner's private control-plane workflows (`general-tasks`, `magpie`) without credentials or hardcoded device paths.
- `SKILL.md` frontmatter is parsed by scripts: `---` delimited, `name:` and `description:` as single-line scalars (no `>` block scalars), no angle brackets in `description`, and only standard Agent Skills keys (`name`, `description`, `disable-model-invocation`, `license`, `compatibility`, `metadata`, `allowed-tools`). A description containing `: ` (or `:\t`) must be quoted: an unquoted one is invalid YAML, and the install CLI skips that skill silently, so the install looks like it worked while the skill is missing.
- Every published skill ships `agents/openai.yaml` advertising the display name, default prompt, and implicit-invocation policy to harnesses that read it. The checker validates allowed keys (`interface.display_name` / `interface.short_description` / `interface.default_prompt`, which must invoke `$<skill-name>`, and `policy.allow_implicit_invocation`, a boolean that must agree with the `SKILL.md` marker).

## Skill invocation

Every skill is exactly one of two kinds, and the split is mechanical so a new skill cannot drift:

- **自动引用 / model-invoked** — the model may fire it on its own. Omit `disable-model-invocation` from `SKILL.md` frontmatter and set `policy.allow_implicit_invocation: true` in `agents/openai.yaml`.
- **手动引用 / user-invoked** — only the human can reach it, by typing `/name` or `$name`; no other skill can call it. Set `disable-model-invocation: true` in `SKILL.md` frontmatter and `policy.allow_implicit_invocation: false` in `agents/openai.yaml`.

Both markers always agree — a skill is user-invoked in every harness or in none — and `just check` enforces the pairing, including that a user-invoked skill ships an `agents/openai.yaml`. This mirrors the [mattpocock/skills](https://github.com/mattpocock/skills/blob/main/.agents/invocation.md) convention.

Decide the kind when you add or edit a skill, by one test: **could the model usefully reach for this autonomously?** If yes, it is model-invoked (the default). Mark it user-invoked only when auto-firing would be wrong or unsafe — the skill performs an irreversible or outward-facing action (commit, push, merge, post, spend), starts a long unattended run, or must be a command the human starts on purpose.

The `description` follows the kind: a model-invoked skill keeps trigger phrasing ("Use when …") so auto-invocation fires; a user-invoked skill reads human-facing — a one-line summary, with the trigger list stripped. Group both in the README under 自动引用 / 手动引用.

## Verify

- `just check-all` before opening a PR: runs `just check`, `just doctor`, and `just test-skills`.
- `just check` after any change: validates README list/section alignment and statistics (`scripts/check-readme-map`), frontmatter key allowlist/description/positive-and-manual trigger phrasing/duplicate-or-overlapping trigger collisions/SKILL.md size cap/invocation pairing/required `agents/openai.yaml`/relative Markdown links and backticked skill asset paths/orphan skill assets/personal paths/secrets/committed `.env` files/private hostnames or LAN/tailnet IPs/private control-plane repo refs outside `oldwinter-mode` (root maintenance docs exempt)/strict UTF-8 & LF-only line endings across text files/strict RFC 8259 `.json` & `.canvas` JSON & Python syntax (skills + repo `scripts/`)/mandatory `scripts/ -> tests/test_*.py` (`scripts/check-skill-contracts`), and the pure-Python checker fixture suites (`scripts/test-*`, no bash dependency).
- `just test-skills` dynamically discovers and runs every `<skill>/tests` unittest suite via `scripts/run-skill-tests`.
- `just doctor` checks the local toolchain (python3, bash, git, just) and verifies the `CLAUDE.md` symlink resolves to `AGENTS.md`; `PASS`/`WARN`/`FAIL`/`SKIP` rows, nonzero exit on any `FAIL`. On Windows, if `bash` resolves to WSL (`System32\bash.exe`), doctor warns because WSL does not share the filesystem for skill hooks/launchers. No env file or services exist in this repo, so the doctor's service inventory is intentionally empty.
- `.claude/skills/verify/` is project-local verification tooling, not a published skill: it drives the real install path (`.scratch/` workspace, evidence under `.scratch/verify-evidence/`) and the gates above, with its feature map in `features/`. `.agents/skills/verify` is a local junction so DeepSeek Harness discovers the same bundle; it is not committed.
