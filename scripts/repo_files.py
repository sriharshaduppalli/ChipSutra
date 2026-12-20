"""Shared helpers for the repo guard scripts (check_secrets, check_no_debris, check_external_names)."""
from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def tracked_files(root: Path = ROOT) -> list[str]:
    """Return every git-tracked path under ``root`` with forward slashes."""
    res = subprocess.run(["git", "ls-files"], cwd=str(root), capture_output=True, text=True, check=True)
    return [line.strip().replace("\\", "/") for line in res.stdout.splitlines() if line.strip()]
