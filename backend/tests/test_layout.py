"""On-disk locations live in core.layout; each is overridable and the code never hand-builds one."""
from __future__ import annotations

import importlib
import os
from pathlib import Path

from core import layout
from core.toolchain import sandbox_tool, wsl_argv, wsl_distro

BACKEND = Path(__file__).resolve().parents[1]


def test_defaults_point_at_the_shipped_tree():
    assert layout.BACKEND_DIR == BACKEND
    assert (layout.GOLDEN_DIR / "README.md").is_file()
    assert (layout.FIXTURES_DIR / "chipsutra_demo.lib").is_file()
    assert layout.EVAL_SUITE_DIR.is_dir()
    assert layout.TOOLS_DIR == BACKEND / "tools"


def test_writable_dirs_follow_env_at_call_time(tmp_path, monkeypatch):
    monkeypatch.delenv("CHIPSUTRA_LEARNING_DIR", raising=False)
    monkeypatch.delenv("CHIPSUTRA_FAILFIX_JSONL", raising=False)
    monkeypatch.setenv("STORAGE_LOCAL_PATH", str(tmp_path / "store"))
    assert layout.storage_dir() == tmp_path / "store"
    assert layout.learning_dir() == tmp_path / "store" / "learning"
    assert layout.failfix_log_path() == tmp_path / "store" / "failfix.jsonl"
    monkeypatch.setenv("CHIPSUTRA_LEARNING_DIR", str(tmp_path / "elsewhere"))
    assert layout.learning_dir() == tmp_path / "elsewhere"


def test_relative_override_is_anchored_at_backend_not_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STORAGE_LOCAL_PATH", "./storage")
    assert layout.storage_dir() == BACKEND / "storage"


def test_read_only_assets_can_be_relocated(tmp_path, monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_KNOWLEDGE_DIR", str(tmp_path / "kb"))
    monkeypatch.setenv("CHIPSUTRA_TOOLS_DIR", str(tmp_path / "bin"))
    try:
        fresh = importlib.reload(layout)
        assert fresh.KNOWLEDGE_DIR == tmp_path / "kb"
        assert fresh.GOLDEN_DIR == tmp_path / "kb" / "golden"
        assert fresh.TOOLS_DIR == tmp_path / "bin"
    finally:
        monkeypatch.delenv("CHIPSUTRA_KNOWLEDGE_DIR")
        monkeypatch.delenv("CHIPSUTRA_TOOLS_DIR")
        importlib.reload(layout)


def test_wsl_distro_is_configurable(monkeypatch):
    monkeypatch.delenv("CHIPSUTRA_WSL_DISTRO", raising=False)
    assert wsl_distro() == "Ubuntu"
    monkeypatch.setenv("CHIPSUTRA_WSL_DISTRO", "Ubuntu-24.04")
    argv = wsl_argv("sh", "-lc", "true")
    assert argv[1:] == ["-d", "Ubuntu-24.04", "-e", "sh", "-lc", "true"]


def test_sandbox_tool_never_returns_a_windows_shim(monkeypatch):
    import shutil

    monkeypatch.delenv("CHIPSUTRA_VERILATOR_BIN", raising=False)
    monkeypatch.setattr(shutil, "which", lambda name: r"C:\x\verilator.bat" if name == "verilator" else None)
    got = sandbox_tool("verilator")
    assert not got.lower().endswith(".bat")
    assert got == ("verilator" if os.name == "nt" else "/usr/bin/verilator")


def test_no_module_builds_its_own_path_from___file__():
    offenders = []
    for py in BACKEND.rglob("*.py"):
        rel = py.relative_to(BACKEND).as_posix()
        if rel.startswith(("tests/", ".venv/", "storage/", "tools/")) or rel in ("core/layout.py", "server.py"):
            continue
        for n, line in enumerate(py.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            # Scripts may only use __file__ to put backend/ (or scripts/) on sys.path.
            if "__file__" in line and not (rel.startswith("scripts/") and ("parents[1]" in line or "sys.path" in line)):
                offenders.append(f"{rel}:{n}: {line.strip()}")
    assert not offenders, "use core.layout:\n" + "\n".join(offenders)
