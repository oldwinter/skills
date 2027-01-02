---
name: orca-repo-consolidate
description: "Inventory and consolidate GitLab/GitHub repos across Orca-managed machines (local host, paired environments, SSH targets): one root folder per machine, flat repo layout, uniform remotes, dup/stale marking, and Orca project-setup repair after moves. Use when the user asks to organize, unify, clean up, or inventory code repos across machines or Orca environments, move repos into a single folder, normalize clone remotes, or fix Orca projects whose paths went dead."
---

# Orca repo consolidate

Consolidate repositories across a **fleet** (POSIX hosts: macOS and Linux): every machine gets one chosen root folder (for example `~/code` or `all-code-in-<host>`) holding
all repos flat, strays moved in with symlink-backs, dups marked `*.stale-<date>` (never
deleted in the same pass), remotes normalized per machine, and Orca project setups repaired
to point at real paths. Invoke `orca-cli` first when Orca state is involved; this skill
assumes it for CLI resolution and `skills get`. For deleting individual stale worktrees without reorganizing repo roots, use `worktree-cleanup` instead.

Two rules guard every step: **verify before moving** (a "dup" is often a symlink or a
worktree hub) and **destructive steps get confirmed** (deleting Orca setups, un-gitting a
folder, removing dirs). Present the inventory + plan first; moves and deletes run only on
approval.

## 1. Scope the fleet

```text
orca host list --json
orca environment list --json
orca project list --json          # durable projects keyed by git remote identity
orca repo list --json             # project host setups (per-host repo registrations)
orca worktree list --limit 10000 --json
```

- `repo list` rows are **setups on a host**, not projects — one project can have several
  setups across machines, and dead-path setups are the cleanup target.
- `worktree list` covers only the issuing host. Its `hostScope.omittedHostIds` /
  `omittedHostSelectors` name the environments it did not scan; re-run per
  `--environment <name>` for a complete picture. An empty list for a host proves nothing.
- SSH access comes from `~/.ssh/config` (`Host` aliases), not from Orca environment names.

## 2. Probe each machine

Run a bounded audit per machine — local directly, remotes via `ssh <alias> 'sh -s <roots>'`
with the script on stdin. Using shell globs at fixed depth stays portable and avoids descending into deep dependency trees:

```sh
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/go/bin:$HOME/bin"  # non-interactive ssh PATH is minimal
for root in "$@"; do
  for d in "${root%/}" "${root%/}"/*/ "${root%/}"/*/*/; do
    d="${d%/}"
    if [ -e "$d/.git" ]; then   # .git dir OR gitfile both count
      url=$(git -C "$d" remote get-url origin 2>/dev/null || echo "-none-")
      br=$(git -C "$d" branch --show-current 2>/dev/null)
      n=$(git -C "$d" status --porcelain 2>/dev/null | wc -l | tr -d ' ')
      echo "REPO $d | br=${br:-DETACHED} | changes=$n | $url"
    elif [ -f "$d/HEAD" ] && [ -d "$d/objects" ] && [ "$(git -C "$d" rev-parse --is-bare-repository 2>/dev/null)" = "true" ]; then
      url=$(git -C "$d" remote get-url origin 2>/dev/null || echo "-none-")
      echo "BARE $d | $url"
    fi
  done
done
gh auth status; glab auth status   # per machine: which accounts, which is active
```

Read the output as **state, not truth** — decode before judging:

- `ls -la` every suspect: a "duplicate" that is a **symlink** into the root is already
  consolidated (same worktree list, same `.git` mtime).
- `BARE` indicates a **bare** repo (legitimate worktree hub, not breakage); `br=DETACHED`
  with `.git` present indicates a **detached HEAD** checkout, not a bare repo.
- An **empty `.git` dir** makes `git -C` silently walk up to the parent repo — the dir then
  impersonates its parent (same branch/changes). Check `.git` is non-empty.
- A dir that is itself a repo **and** holds nested repos is an umbrella/virtual monorepo:
  `git ls-files` shows its tracked entries (nested repos appear as gitlinks).
- Check `git -C <repo> worktree list` — more than one line means a **worktree hub** whose
  linked checkouts point back at its path.

Report per machine: root folder presence, stray repos, real dups, remote-style mix, gh/glab
accounts. Then propose the plan and wait for decisions on naming and dedupe policy.

## 3. Move and mark

Standard move with symlink-back:

```sh
mv <repo> <root>/<name>
ln -s <root>/<name> <old-path>     # symlink-back at every vacated path
```

- **Symlink-back is the load-bearing step.** Linked worktrees store two-way absolute
  pointers (`<wt>/.git` file → `<parent>/.git/worktrees/<name>`; parent's
  `.git/worktrees/<name>/gitdir` → wt path). Moving a hub repo and symlinking its old path
  keeps both directions resolving with zero pointer edits. Verify with
  `git -C <moved> worktree list` and `git -C <linked-wt> status`.
- Moving a **worktree dir itself**: prefer native `git -C <parent> worktree move <old-wt> <new-wt>`
  (or `git -C <parent> worktree repair <new-wt>` after a manual move). Only if repairing
  pointers manually, update both files consistently:
  `echo "gitdir: <parent>/.git/worktrees/<n>" > <new-wt>/.git` and
  `echo "<new-wt>/.git" > <parent>/.git/worktrees/<n>/gitdir`.
- **Dups**: same remote + same HEAD → likely one is a symlink (re-check). Same remote,
  different HEAD → real dup: move to `<name>.stale-<yyyymmdd>` as a sibling, never delete in
  the same pass. Name conflicts on move-in get `.stale` too; symlink the vacated path to the
  canonical copy.
- `mv src/.worktrees dst/.worktrees` **nests** when `dst/.worktrees` already exists — move
  entries one by one after verifying no destination collision (including dotfiles), then
  `rmdir src/.worktrees`.

## 4. Un-git a folder (umbrella → plain dir)

1. `git status -sb` and `git log origin/HEAD..HEAD` — confirm nothing unpushed.
2. `mv .git .git.stale-<date>` — instant, reversible un-git; tracked files stay as plain
   files, gitlink entries simply stop meaning anything.
3. Re-import the remote later by deleting `.git.stale-*` or cloning fresh.

## 5. Normalize remotes — per machine, not per fleet

- GitLab: `ssh://git@<host>:<port>/<group>/<repo>.git` is self-contained; a `Host` alias
  remote like `gitlab-local:...` works only where that ssh config block exists **and**
  carries the right `IdentityFile`. Rewriting alias remotes to explicit URLs can silently
  drop the pinned key and break auth. Keep whichever style the machine already uses
  uniformly; convert only true outliers (`http://` → ssh, `git@github.com:` → https).
- GitHub: match `gh auth status` Git-operations protocol (`https` or `ssh` as configured on that machine).

## 6. Repair Orca setups after moves

`orca project setup-update --path` refuses repo-backed setups ("must be changed by
re-importing"): repair = **delete + re-import**.

```text
orca project setup-delete --setup <full-uuid> --force [--environment <env>] --json
orca repo add --path <new-abs-path> [--environment <env>] --json
```

- `repo add` re-joins the same durable project via git remote identity — no project dup is
  created.
- `--force` is required when the setup has saved workspace details or open terminals; the
  records are stale metadata once the path is dead.
- Setups whose old path still resolves **through a symlink** need no repair — re-check
  rather than churn.
- Truncated ids fail with "not found": take the full UUID from
  `orca project setups --environment <env> --json`.

## 7. Report

End state per machine: root folder, repo count, `.stale` list, remaining strays, setups
repaired. Flag repos with `-none-` remote, non-repo dirs inside the root, and anything left
deliberately unmoved (deploy-embedded checkouts, bare hubs).
