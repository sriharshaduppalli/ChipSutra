"""The model mirror must not silently drift from the canonical files.

Two failures this pins:

1. The public repo served v1.2.1 for months while the product ran v1.8.1 —
   different SYSTEM prompt, num_ctx 8192 vs 4096, repeat_penalty 1.06 vs 1.05.
   A customer following the README got a different model than the app.
2. Inside the canonical dir, VERSION said 1.2.6 while the Modelfiles claimed
   1.2.2, 1.2.3 and 1.2.7. Nobody could tell which was current.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "export_vlsi_llm.py"


def _load():
    spec = importlib.util.spec_from_file_location("export_vlsi_llm", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["export_vlsi_llm"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def ex():
    return _load()


def _fake_tree(tmp_path, version="1.8.1", headers=None, card_version=None):
    """Build a minimal canonical tree so tests never touch the real one."""
    models = tmp_path / "models" / "chipsutra-vlsi"
    knowledge = tmp_path / "backend" / "knowledge"
    models.mkdir(parents=True)
    knowledge.mkdir(parents=True)
    (models / "VERSION").write_text(version + "\n", encoding="utf-8")

    headers = headers or {}
    for name in ex_mod.MODELFILE_MAP:
        hdr = headers.get(name, f"# ChipSutra-VLSI-LLM v{version} — test")
        (models / name).write_text(hdr + '\nFROM qwen2.5-coder:3b\n', encoding="utf-8")
    for name in ex_mod.RAG_MAP:
        (knowledge / name).write_text(f"# {name}\n", encoding="utf-8")

    if card_version is not None:
        learning = models / "learning"
        learning.mkdir()
        (learning / "MODEL_CARD.md").write_text(
            f"Prompt/Modelfile version `{card_version}`.\n", encoding="utf-8"
        )
    return models


# Loaded once so the closure above can reference the maps.
ex_mod = _load()


# ---------------- internal consistency ----------------
def test_consistent_tree_reports_no_drift(ex, tmp_path, monkeypatch):
    models = _fake_tree(tmp_path)
    monkeypatch.setattr(ex, "MODELS", models)
    assert ex.version_drift() == []


def test_mismatched_modelfile_header_is_caught(ex, tmp_path, monkeypatch):
    """The real failure: VERSION 1.2.6 but Modelfile says 1.2.3."""
    models = _fake_tree(
        tmp_path,
        version="1.8.1",
        headers={"Modelfile.3b": "# ChipSutra-VLSI-LLM v1.2.7 — 3B default"},
    )
    monkeypatch.setattr(ex, "MODELS", models)
    problems = ex.version_drift()
    assert any("Modelfile.3b" in p for p in problems)
    assert any("1.8.1" in p for p in problems)


def test_stale_model_card_is_caught(ex, tmp_path, monkeypatch):
    """A mirror can match while both copies lie about the version."""
    models = _fake_tree(tmp_path, version="1.8.1", card_version="1.8.0")
    monkeypatch.setattr(ex, "MODELS", models)
    problems = ex.version_drift()
    assert any("MODEL_CARD" in p for p in problems)


def test_current_model_card_passes(ex, tmp_path, monkeypatch):
    models = _fake_tree(tmp_path, version="1.8.1", card_version="1.8.1")
    monkeypatch.setattr(ex, "MODELS", models)
    assert ex.version_drift() == []


def test_missing_version_file_is_reported(ex, tmp_path, monkeypatch):
    models = tmp_path / "models" / "chipsutra-vlsi"
    models.mkdir(parents=True)
    monkeypatch.setattr(ex, "MODELS", models)
    assert ex.version_drift()


# ---------------- mirror comparison ----------------
def test_missing_file_in_mirror_is_drift(ex, tmp_path, monkeypatch):
    models = _fake_tree(tmp_path / "canon")
    monkeypatch.setattr(ex, "MODELS", models)
    monkeypatch.setattr(ex, "KNOWLEDGE", tmp_path / "canon" / "backend" / "knowledge")
    mirror = tmp_path / "mirror"
    (mirror / ".git").mkdir(parents=True)
    rep = ex.compare(mirror)
    assert rep["missing_in_repo"], "an empty mirror must report missing files"
    assert not rep["same"]


def test_identical_mirror_is_in_sync(ex, tmp_path, monkeypatch):
    models = _fake_tree(tmp_path / "canon")
    knowledge = tmp_path / "canon" / "backend" / "knowledge"
    monkeypatch.setattr(ex, "MODELS", models)
    monkeypatch.setattr(ex, "KNOWLEDGE", knowledge)

    mirror = tmp_path / "mirror"
    (mirror / ".git").mkdir(parents=True)
    for src, dst_rel, _label in ex.pairs():
        dst = mirror / dst_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())

    rep = ex.compare(mirror)
    assert rep["differs"] == [] and rep["missing_in_repo"] == []
    assert rep["same"]


def test_changed_content_is_drift(ex, tmp_path, monkeypatch):
    models = _fake_tree(tmp_path / "canon")
    knowledge = tmp_path / "canon" / "backend" / "knowledge"
    monkeypatch.setattr(ex, "MODELS", models)
    monkeypatch.setattr(ex, "KNOWLEDGE", knowledge)

    mirror = tmp_path / "mirror"
    (mirror / ".git").mkdir(parents=True)
    for src, dst_rel, _label in ex.pairs():
        dst = mirror / dst_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())

    # Simulate the old repo: a stale VERSION.
    (mirror / "VERSION").write_text("1.2.1\n", encoding="utf-8")
    rep = ex.compare(mirror)
    assert any(rel == "VERSION" for _label, rel in rep["differs"])
