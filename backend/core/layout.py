"""Every on-disk location the backend reads or writes, in one place, each overridable.

Read-only assets ship with the code and resolve once at import. Writable data resolves on
every call, so a test or an operator can move it with an env var (no monkeypatching, no
restart for the next call). A relative override is taken against the backend directory,
never the process cwd: the launchers already start there, and a script run from the repo
root no longer writes a stray `./storage`.
"""
from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent


def resolve_dir(env: str, default: Path) -> Path:
    """`$env` as a path (relative -> under BACKEND_DIR), else `default`."""
    raw = (os.environ.get(env) or "").strip()
    if not raw:
        return default
    p = Path(raw).expanduser()
    return p if p.is_absolute() else BACKEND_DIR / p


# ---- read-only assets shipped with the backend --------------------------------
KNOWLEDGE_DIR = resolve_dir("CHIPSUTRA_KNOWLEDGE_DIR", BACKEND_DIR / "knowledge")
GOLDEN_DIR = KNOWLEDGE_DIR / "golden"
FIXTURES_DIR = resolve_dir("CHIPSUTRA_FIXTURES_DIR", BACKEND_DIR / "fixtures")
EVAL_SUITE_DIR = resolve_dir("CHIPSUTRA_EVAL_SUITE_DIR", BACKEND_DIR / "scripts" / "eval_suite")
TOOLS_DIR = resolve_dir("CHIPSUTRA_TOOLS_DIR", BACKEND_DIR / "tools")
VENV_DIR = BACKEND_DIR / ".venv"

# Repo-level, so absent inside the backend image (built from backend/ alone).
MODELFILES_REL = "models/chipsutra-vlsi"
MODELFILES_DIR = resolve_dir("CHIPSUTRA_MODELFILES_DIR", REPO_DIR / MODELFILES_REL)


# ---- writable data, resolved per call -----------------------------------------
def storage_dir() -> Path:
    return resolve_dir("STORAGE_LOCAL_PATH", BACKEND_DIR / "storage")


def learning_dir() -> Path:
    return resolve_dir("CHIPSUTRA_LEARNING_DIR", storage_dir() / "learning")


def failfix_log_path() -> Path:
    return resolve_dir("CHIPSUTRA_FAILFIX_JSONL", storage_dir() / "failfix.jsonl")


def shown_path(path: Path) -> str:
    """Path for API responses and committed files: repo-relative, else just the name.

    Absolute paths would expose the server's or a developer's account name and layout.
    """
    try:
        return Path(path).resolve().relative_to(REPO_DIR).as_posix()
    except ValueError:
        return Path(path).name
