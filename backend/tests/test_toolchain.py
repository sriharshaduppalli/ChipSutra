"""toolchain.json is the single source of truth; every copy and lookup must follow it."""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

from core import toolchain as backend_tc

REPO = Path(__file__).resolve().parents[2]


def _cli():
    spec = importlib.util.spec_from_file_location("toolchain_cli", REPO / "scripts" / "toolchain.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_repo_copies_match_toolchain_json():
    cli = _cli()
    assert cli.check(cli.load()) == []


def test_backend_constants_are_the_toolchain_values():
    flat = _cli().flatten(json.loads((REPO / "toolchain.json").read_text(encoding="utf-8")))
    assert backend_tc.MODEL_DEFAULT == flat["models.default"]
    assert backend_tc.MODEL_FAST == flat["models.fast"]
    assert backend_tc.MODEL_LARGE == flat["models.large"]
    assert str(backend_tc.OLLAMA_PORT) == flat["ports.ollama"]


def _sandbox_repo(cli, tmp_path, monkeypatch):
    for rel in {f for m in cli.MIRRORS for f in m.files}:
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / rel, dst)
    shutil.copytree(REPO / ".github" / "workflows", tmp_path / ".github" / "workflows", dirs_exist_ok=True)
    mf = cli.load()["paths"]["modelfiles"]
    shutil.copytree(REPO / mf, tmp_path / mf, dirs_exist_ok=True)
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "WORKFLOWS_DIR", tmp_path / ".github" / "workflows")


def test_sync_propagates_a_change_and_check_catches_the_old_copies(tmp_path, monkeypatch):
    cli = _cli()
    _sandbox_repo(cli, tmp_path, monkeypatch)
    tc = cli.load()
    tc["runtime"]["node"] = "26"
    tc["images"]["node"] = "node:26-slim"
    tc["ports"]["backend"] = 9001
    tc["models"]["fast"] = "chipsutra-vlsi:3b-ft"
    mf_dir = tmp_path / tc["paths"]["modelfiles"]
    (mf_dir / "Modelfile.3b-ft").write_text(f"# ft\nFROM {tc['models']['fast_base']}\n", encoding="utf-8")

    drift = cli.check(tc)
    assert any("frontend/Dockerfile" in e and "node:26-slim" in e for e in drift)
    assert any("docker-compose.yml" in e and "9001" in e for e in drift)

    changed = cli.sync(tc)
    assert "frontend/Dockerfile" in changed and "backend/core/toolchain.py" in changed
    assert cli.check(tc) == []
    assert "FROM node:26-slim AS builder" in (tmp_path / "frontend/Dockerfile").read_text(encoding="utf-8")
    compose = (tmp_path / "docker-compose.yml").read_text(encoding="utf-8")
    assert '- "9001:8001"' in compose and "REACT_APP_BACKEND_URL: http://localhost:9001" in compose
    assert 'MODEL_FAST = "chipsutra-vlsi:3b-ft"' in (tmp_path / "backend/core/toolchain.py").read_text(
        encoding="utf-8"
    )


def test_check_models_requires_a_modelfile_per_tag(tmp_path, monkeypatch):
    cli = _cli()
    _sandbox_repo(cli, tmp_path, monkeypatch)
    tc = cli.load()
    tc["models"]["large"] = "chipsutra-vlsi:70b"
    assert any("models.large" in e and "Modelfile.70b" in e for e in cli.check_models(tc))


def test_check_models_requires_fast_base_to_match_from(tmp_path, monkeypatch):
    cli = _cli()
    _sandbox_repo(cli, tmp_path, monkeypatch)
    tc = cli.load()
    tc["models"]["fast_base"] = "some-other-base:3b"
    assert any("fast_base" in e for e in cli.check_models(tc))


def test_check_rejects_node_image_that_disagrees_with_runtime():
    cli = _cli()
    tc = cli.load()
    tc["images"]["node"] = "node:22-slim"
    assert any("images.node" in e for e in cli.check(tc))


def test_check_rejects_literal_workflow_versions(tmp_path, monkeypatch):
    cli = _cli()
    _sandbox_repo(cli, tmp_path, monkeypatch)
    (tmp_path / ".github/workflows/x.yml").write_text(
        "jobs:\n  a:\n    steps:\n      - uses: actions/setup-node@v7\n        with:\n          node-version: \"20\"\n",
        encoding="utf-8",
    )
    assert any("x.yml" in e and "literal node-version" in e for e in cli.check(cli.load()))


def test_env_override_wins_and_a_bad_override_means_absent(tmp_path, monkeypatch):
    fake = tmp_path / "yosys-custom"
    fake.write_text("", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setenv("CHIPSUTRA_YOSYS_BIN", str(fake))
    assert backend_tc.find_tool("yosys") == str(fake)
    monkeypatch.setenv("CHIPSUTRA_YOSYS_BIN", str(tmp_path / "missing"))
    monkeypatch.setattr(shutil, "which", lambda name: None if "missing" in name else f"/usr/bin/{name}")
    assert backend_tc.find_tool("yosys") is None


def test_candidates_are_tried_in_order(monkeypatch):
    monkeypatch.delenv("CHIPSUTRA_MAKE_BIN", raising=False)
    monkeypatch.setattr(shutil, "which", lambda name: "C:/mingw/bin/mingw32-make.exe" if name == "mingw32-make" else None)
    assert backend_tc.find_tool("make") == "C:/mingw/bin/mingw32-make.exe"


def test_tools_are_only_looked_up_through_the_registry():
    backend = REPO / "backend"
    offenders = []
    for py in backend.rglob("*.py"):
        rel = py.relative_to(backend).as_posix()
        if rel.startswith(("tests/", ".venv/")) or rel == "core/toolchain.py":
            continue
        for n, line in enumerate(py.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if ".which(" in line:
                offenders.append(f"{rel}:{n}: {line.strip()}")
    assert not offenders, "use core.toolchain.find_tool / has_tool:\n" + "\n".join(offenders)


@pytest.mark.parametrize("key", sorted(backend_tc.TOOLS))
def test_every_tool_has_an_override_variable(key):
    assert backend_tc.tool_env_var(key).startswith("CHIPSUTRA_")
