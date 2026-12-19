"""CI guard: fail if scratch logs, root debris, or secrets are tracked in git."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_EXACT = {
    "test_result.md",
    "f2.log",
    "backend/.env",
    "frontend/.env",
    ".env",
}

FORBIDDEN_PREFIXES = (
    "backend/storage/",
)


def tracked_files() -> list[str]:
    res = subprocess.run(
        ["git", "ls-files"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    return [line.strip().replace("\\", "/") for line in res.stdout.splitlines() if line.strip()]


def find_violations(paths: list[str]) -> list[str]:
    bad: list[str] = []
    for p in paths:
        if p in FORBIDDEN_EXACT:
            bad.append(f"{p} (forbidden tracked file)")
            continue
        if any(p.startswith(pref) for pref in FORBIDDEN_PREFIXES):
            bad.append(f"{p} (runtime storage must not be tracked)")
            continue
        if p.endswith(".log") and not p.startswith(("backend/tests/fixtures/", "docs/")):
            bad.append(f"{p} (tracked .log file outside fixtures)")
    return bad


def main() -> int:
    bad = find_violations(tracked_files())
    if bad:
        sys.stderr.write("Tracked repository debris detected:\n")
        for item in bad:
            sys.stderr.write(f"  - {item}\n")
        return 1
    print("check_no_debris: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
