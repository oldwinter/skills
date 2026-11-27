#!/usr/bin/env python3
"""agent-autoresearch controller entrypoint.

The researcher (any coding agent with a shell) chooses hypotheses and edits
code. This controller owns everything that has to be trustworthy: measurement,
the keep-or-revert decision, git history, and the append-only experiment log.

Standard library only. Python 3.8+. Run `autoresearch.py --help`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from autoresearch_lib.cli import build_parser, main  # noqa: E402, F401
from autoresearch_lib.common import (  # noqa: E402, F401
    ARError,
    Halt,
    decide,
    norm_path,
    parse_asi,
    within,
)
from autoresearch_lib.runner import parse_metrics  # noqa: E402, F401
from autoresearch_lib.state import Lock, Session, State, pid_alive, replay  # noqa: E402, F401

if __name__ == "__main__":
    raise SystemExit(main())
