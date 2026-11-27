# Skill test suites

The skills that ship code also ship unittest suites. They are slower than the gates and are deliberately not part of `just check`, so a change to a script-bearing skill needs this drive explicitly.

## Sub-features

- `just test-skills` delegates to `python3 scripts/run-skill-tests`, which discovers every published `<skill>/tests` directory automatically and fails hard if any discovered suite runs 0 tests.
- One suite at a time when only one skill changed: `python3 scripts/run-skill-tests --suite <skill>` or `python3 -m unittest discover -s <skill>/tests -q`.
- The suites are Python-only; `bash` is not required for them.

## How to get to it (user POV)

README → 校验 lists `just test-skills` and `just check-all` next to `just check`. `just test-skills` discovers all script-bearing skill test suites automatically so adding a new skill suite requires no `justfile` edit.

## Driving it with unittest

```powershell
just test-skills 1> (Join-Path $ev "test-skills.txt") 2> (Join-Path $ev "test-skills.err"); "test-skills exit=$LASTEXITCODE"
```

```bash
just test-skills > "$ev/test-skills.txt" 2> "$ev/test-skills.err"; echo "test-skills exit=$?"
```

Observable end state that proves it works:

- exit `0`;
- `test-skills.txt` lists one `PASS <skill>/tests Ran N tests in ...` line per discovered suite and ends with `run-skill-tests: M/M suites passed (K tests)`;
- no `FAIL` line appears in `test-skills.err`.

A single suite, with the same evidence discipline (note: direct `unittest` prints `Ran N tests` to stderr, so merge streams with `2>&1`):

```powershell
python3 -m unittest discover -s loop-kit/tests -q 1> (Join-Path $ev "loop-kit-tests.txt") 2>&1
"loop-kit exit=$LASTEXITCODE"
```

```bash
python3 -m unittest discover -s loop-kit/tests -q > "$ev/loop-kit-tests.txt" 2>&1
echo "loop-kit exit=$?"
```

## Gotchas

- Direct `python3 -m unittest discover` writes `Ran N tests` to **stderr** and exits `0` on a missing/empty directory; prefer `just test-skills` / `python3 scripts/run-skill-tests --suite <skill>`, which prints structured summaries to stdout and fails on 0 tests.
- The suites run from the repo root (the recipes do), so paths inside tests are relative to it; running from elsewhere can pass vacuously.
- This target is slow (unittest discovery across skill trees). It is a separate drive from `just check` because `check` must stay fast.
- Python bytecode from a run lands in `__pycache__/` directories, which `.gitignore` already covers.
