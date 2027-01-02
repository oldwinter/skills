# The bench

Reference for reading the bench (step 1) and casting (step 3).

## Read it live

`magpie ls` prints every harness magpie manages, the model and effort each is wired to, and the config file it wrote. Read the model there, not from memory: names rotate, and a harness you used last month may now point at a different shelf.

`magpie <agent>` shows one harness in full; `magpie <agent> <field>` shows one field. Neither changes anything. For the harness build itself, run its CLI's `--version`: `magpie ls` dates the model wiring, the CLI version dates the harness.

The bench is two sets intersected:

- **Installed**: listed by `magpie ls`. A `CLI not found` row is not installed.
- **Launchable by Orca**: reported live by `orca agent installed --json` (pass `--environment <selector>` for a remote worker server).

`orca account list --json` reports Orca-managed sign-ins only; a system-configured harness shows empty there and still runs. A launch that fails readiness is the real availability test.

On `--on` / `--environment`, the bench belongs to that server. Run `orca agent installed --environment <selector> --json` or read its config there.

With no `magpie`, read each harness's own config and `--version`, and say the bench was read the hard way.

## Harness map

| Orca id | Reach and prior | Cast it for | Watch |
| --- | --- | --- | --- |
| `claude` | Skills, hooks, subagents, broad tool surface; strong long-form reasoning | architecture, specs, general implementation, integration | reviewing Claude with Claude is a second sample, not independence |
| `codex` | Sandboxed repo work, strong at diffs, tests, backend systems | backend, review, verification | its own config (`~/.codex/config.toml`); verify a skill exists before relying on it |
| `grok` | Live X and web reach | external research, market and chatter checks | not the hand for repo-scale edits |
| `antigravity` (Agy) | Browser/preview loop, visual judgement | UI implementation, visual QA | absent on many machines; confirm before casting |
| `cursor` | IDE-grade navigation and edit | UI or editor-adjacent work when Agy is out | model comes from its own config |
| `pi`, `omp` | Multi-provider shelves; OMP takes model roles and `provider/model:level` selectors | roles where the model shelf matters more than harness features | model ids are namespaced (e.g., `magpie/...` when routed via magpie; check with `orca agent models --agent pi`) |
| `muse`, `zcode`, `opencode` | Specialized harnesses | only when installed and the user names one | do not assume a model shelf |

The map is a default. Evidence from the bench, the user's standing split, or a failed run outranks it.

## Model policy

The model is a property of the harness config, not of the swarm. The cast picks the harness; the harness arrives with the model magpie wired to it. That keeps the skill from carrying a model table that is wrong next month.

Three cases where the model is named explicitly:

1. **The user named it.** Pass `--model` (and `--effort` only with it).
2. **A declared race.** The model is the variable under test; name it per arm before dispatch.
3. **A tier change is the point of the role.** Propose it, get a yes, then change magpie rather than the dispatch: `magpie <agent> <model>`, and `magpie save <profile>` to make the shelf reusable. Rewiring affects every future run.

Effort follows the same rule. The orchestration guide says `--effort` requires `--model`; a harness default is already an effort choice.

## Refresh the slate

Re-read the live bench (`magpie ls` + `orca agent installed --json`) when a launch fails readiness or after changing harness defaults. Keep per-user or per-project overrides in project/user config or chat cast tables rather than mutating an installed `SKILL.md` in place. Keep the table small: six roles is a slate, twenty is a catalog.

## Cast table

Use this shape, in chat, before or with the dispatch:

| Role | Harness (id) | Model | Fallback | Artifact | Done predicate |
| --- | --- | --- | --- | --- | --- |
| Backend | codex | config | claude | `src/api/*` | tests green, contract unchanged |
| Review | claude | config | grok | `reports/review.md` | every finding fixed or recorded |

The table is the contract. If a worker's artifact or predicate is not in it, the cast is incomplete.
