#!/usr/bin/env python3
"""Run the backend suite the way CI should run it: everything, minus services.

Previously this script carried a hardcoded list of 24 test files out of 82. CI
therefore reported green while ~460 tests never ran — including the sandbox, the
durable job layer, the coverage parser, the org/billing model, and the sign-off
evidence record. A green build said nothing about the code that matters most.

Now it discovers the whole `tests/` directory. Files that need a running API are
excluded by `tests/conftest.py` via LIVE_SERVER_FILES, which is the single place
that policy lives.

Anything that cannot run on a clean machine goes in EXCLUDE with a reason, so the
list stays short and auditable rather than becoming another silent filter.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
TESTS = BACKEND / "tests"

# Excluded with a reason. Keep this list short; a growing list means CI is
# quietly not testing the product.
#
# Live-server files (backend_test.py, test_iteration_2..5) are NOT listed here:
# tests/conftest.py already skips them when REACT_APP_BACKEND_URL is unset, and
# that is the single place that policy should live. Duplicating it here would
# create two sources of truth that drift.
EXCLUDE: set[str] = set()


def run(args: list[str]) -> int:
    print(f"\n$ pytest {' '.join(args)}", flush=True)
    env = dict(os.environ)
    # Force a local URI so a developer Atlas `MONGO_URL` in the shell / .env cannot
    # block collection on DNS SRV lookups or bill a remote cluster during unit CI.
    env["MONGO_URL"] = "mongodb://localhost:27017"
    env["DB_NAME"] = "chipsutra_ci"
    # A unit run must not require a live model or API. Tests that need them skip
    # themselves; clearing these here makes that explicit rather than accidental.
    env.pop("REACT_APP_BACKEND_URL", None)
    return subprocess.run(
        [sys.executable, "-m", "pytest", *args], cwd=BACKEND, env=env
    ).returncode


def discover() -> list[str]:
    """Every test module under tests/, as paths relative to backend/."""
    if not TESTS.is_dir():
        return []
    out = []
    for p in sorted(TESTS.glob("test_*.py")):
        out.append(f"tests/{p.name}")
    return out


def main() -> int:
    files = discover()
    if not files:
        print("No test modules found under backend/tests — nothing to run.")
        return 1

    print(f"Discovered {len(files)} test modules under backend/tests")

    args = ["-n", "0", "-q"]
    for item in sorted(EXCLUDE):
        print(f"  deselected: {item}")
        args += ["--deselect", item]
    args += files

    return run(args)


if __name__ == "__main__":
    sys.exit(main())
