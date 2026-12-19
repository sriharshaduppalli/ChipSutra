"""Configure local Git hooks (`.githooks/`) for ChipSutra and related repos.

Usage:
    python scripts/install_git_hooks.py
"""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOKS_DIR = ROOT / ".githooks"


def main() -> int:
    for hook in HOOKS_DIR.iterdir():
        if hook.is_file():
            try:
                hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            except OSError:
                pass
    subprocess.run(
        ["git", "config", "core.hooksPath", ".githooks"],
        cwd=str(ROOT),
        check=True,
    )
    if os.name == "nt":
        # Keep LF files intact on checkout when switching branches on Windows.
        subprocess.run(
            ["git", "config", "core.autocrlf", "input"],
            cwd=str(ROOT),
            check=False,
        )
    print("Configured git core.hooksPath -> .githooks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
