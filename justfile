# Skills repository task runner

default: check

# Fast gates: README map, skill contracts, and checker/doctor fixture tests
check: check-readme-map check-skill-contracts test-readme-map test-skill-contracts test-doctor

# Full gates: fast contracts, toolchain doctor, and all discovered skill unit tests (run before PR)
check-all: check doctor test-skills

# Local toolchain health: python3, resolved bash path, git, just, CLAUDE.md symlink
doctor:
    python3 scripts/doctor

check-readme-map:
    python3 scripts/check-readme-map

check-skill-contracts:
    python3 scripts/check-skill-contracts

test-readme-map:
    python3 scripts/test-check-readme-map

test-skill-contracts:
    python3 scripts/test-check-skill-contracts

test-doctor:
    python3 scripts/test-doctor

# Dynamically discover and run every published skill's unittest suite (fails on 0 tests)
test-skills:
    python3 scripts/run-skill-tests
