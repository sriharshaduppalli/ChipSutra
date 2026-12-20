"""The model mirror must not silently drift from the canonical files.

Two failures this pins:

1. The public repo served v1.2.1 for months while the product ran v1.8.1 —
   different SYSTEM prompt, num_ctx 8192 vs 4096, repeat_penalty 1.06 vs 1.05.
   A customer following the README got a different model than the app.
2. Inside the canonical dir, VERSION said 1.2.6 while the Modelfiles claimed
   1.2.2, 1.2.3 and 1.2.7. Nobody could tell which was current.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "export_vlsi_llm.py"
BOOTSTRAP = ROOT / "models" / "chipsutra-vlsi" / "ollama-bootstrap.sh"
TAGS = ("1.5b", "3b", "7b", "14b")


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
    for tag in TAGS:
        name = f"Modelfile.{tag}"
        hdr = headers.get(name, f"# ChipSutra-VLSI-LLM v{version} — test")
        (models / name).write_text(f"{hdr}\nFROM base-model:{tag}\n", encoding="utf-8")
    (models / "Modelfile.ft.example").write_text("# template\nFROM ./model.gguf\n", encoding="utf-8")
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


def _canon(ex, tmp_path, monkeypatch, **kw):
    models = _fake_tree(tmp_path / "canon", **kw)
    monkeypatch.setattr(ex, "MODELS", models)
    monkeypatch.setattr(ex, "KNOWLEDGE", tmp_path / "canon" / "backend" / "knowledge")
    return models


def _publish(ex, mirror):
    (mirror / ".git").mkdir(parents=True, exist_ok=True)
    for _label, dst_rel, data in ex.outputs():
        dst = mirror / dst_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)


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
    _canon(ex, tmp_path, monkeypatch)
    mirror = tmp_path / "mirror"
    _publish(ex, mirror)
    rep = ex.compare(mirror)
    assert rep["differs"] == [] and rep["missing_in_repo"] == [] and rep["stale_in_repo"] == []
    assert rep["same"]


def test_changed_content_is_drift(ex, tmp_path, monkeypatch):
    _canon(ex, tmp_path, monkeypatch)
    mirror = tmp_path / "mirror"
    _publish(ex, mirror)
    # Simulate the old repo: a stale VERSION.
    (mirror / "VERSION").write_text("1.2.1\n", encoding="utf-8")
    rep = ex.compare(mirror)
    assert any(rel == "VERSION" for _label, rel in rep["differs"])


def test_crlf_checkout_is_not_drift(ex, tmp_path, monkeypatch):
    """A Windows clone with core.autocrlf must not look out of date."""
    _canon(ex, tmp_path, monkeypatch)
    mirror = tmp_path / "mirror"
    _publish(ex, mirror)
    env = mirror / "toolchain.env"
    env.write_bytes(env.read_bytes().replace(b"\n", b"\r\n"))
    assert ex.compare(mirror)["differs"] == []


# ---------------- discovery: no per-tag edits in the exporter ----------------
def test_every_modelfile_is_published_without_editing_the_exporter(ex, tmp_path, monkeypatch):
    models = _canon(ex, tmp_path, monkeypatch)
    (models / "Modelfile.32b").write_text("# ChipSutra-VLSI-LLM v1.8.1 — 32B\nFROM base-model:32b\n", encoding="utf-8")
    dests = {dst.as_posix() for _l, dst, _d in ex.outputs()}
    assert {f"modelfiles/Modelfile.{t}" for t in TAGS + ("32b",)} <= dests
    assert "modelfiles/Modelfile.ft.example" not in dests


def test_modelfile_dropped_from_canon_is_stale_in_mirror(ex, tmp_path, monkeypatch):
    models = _canon(ex, tmp_path, monkeypatch)
    mirror = tmp_path / "mirror"
    _publish(ex, mirror)
    (models / "Modelfile.1.5b").unlink()
    rep = ex.compare(mirror)
    assert ("model Modelfile.1.5b", "modelfiles/Modelfile.1.5b") in rep["stale_in_repo"]


def test_modelfile_without_from_is_reported(ex, tmp_path, monkeypatch):
    models = _canon(ex, tmp_path, monkeypatch)
    (models / "Modelfile.7b").write_text("# ChipSutra-VLSI-LLM v1.8.1 — 7B\n", encoding="utf-8")
    assert any("Modelfile.7b" in p and "FROM" in p for p in ex.version_drift())


# ---------------- toolchain.env: the mirror's single settings file ----------------
def _env(text):
    return dict(line.split("=", 1) for line in text.splitlines() if line and not line.startswith("#"))


def test_mirror_env_comes_from_toolchain_json(ex):
    tc = json.loads((ROOT / "toolchain.json").read_text(encoding="utf-8"))
    env = _env(ex.mirror_env())
    name, tag = tc["models"]["fast"].split(":", 1)
    assert env == {
        "CHIPSUTRA_VLSI_MODEL": name,
        "CHIPSUTRA_VLSI_DEFAULT_TAG": tag,
        "OLLAMA_URL": f"http://localhost:{tc['ports']['ollama']}",
        "OLLAMA_DOWNLOAD_URL": tc["ollama"]["download_url"],
        "OLLAMA_WINGET_ID": tc["ollama"]["winget_id"],
        "CHIPSUTRA_PYTHON_VERSION": tc["runtime"]["python"],
    }
    assert (ROOT / tc["paths"]["modelfiles"] / f"Modelfile.{tag}").is_file()


def test_mirror_env_follows_a_toolchain_change(ex):
    tc = json.loads((ROOT / "toolchain.json").read_text(encoding="utf-8"))
    tc["models"]["fast"] = "chipsutra-vlsi:7b"
    tc["ports"]["ollama"] = 12345
    env = _env(ex.mirror_env(tc))
    assert env["CHIPSUTRA_VLSI_DEFAULT_TAG"] == "7b"
    assert env["OLLAMA_URL"] == "http://localhost:12345"


def test_mirror_env_is_published(ex):
    assert any(dst.as_posix() == "toolchain.env" for _l, dst, _d in ex.outputs())


# ---------------- container bootstrap: tag -> Modelfile -> FROM ----------------
def test_bootstrap_has_no_per_tag_table():
    """Adding a size must not need a bootstrap edit; the base comes from FROM."""
    text = BOOTSTRAP.read_text(encoding="utf-8")
    assert "qwen2.5-coder:" not in text
    assert 'MF="Modelfile.${MODEL##*:}"' in text


@pytest.mark.skipif(os.name != "posix" or not shutil.which("sh"), reason="needs a POSIX sh")
@pytest.mark.parametrize("tag", ["7b", "32b"])
def test_bootstrap_pulls_the_modelfile_base(tmp_path, tag):
    mf = tmp_path / "modelfiles"
    mf.mkdir()
    (mf / f"Modelfile.{tag}").write_text(f"# hdr\nFROM   some-base:{tag}\n", encoding="utf-8")
    (mf / "VERSION").write_text("9.9.9\n", encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "calls.log"
    stub = bindir / "ollama"
    stub.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n[ "$1" != show ]\n', encoding="utf-8")
    stub.chmod(0o755)
    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", OLLAMA_MODEL=f"chipsutra-vlsi:{tag}",
               MODELFILE_DIR=str(mf), OLLAMA_BOOTSTRAP_MARKER=str(tmp_path / "marker"))
    subprocess.run(["sh", str(BOOTSTRAP)], env=env, check=True, capture_output=True, text=True)
    calls = log.read_text(encoding="utf-8").splitlines()
    assert f"pull some-base:{tag}" in calls
    assert f"create chipsutra-vlsi:{tag} -f {mf}/Modelfile.{tag}" in calls
    assert (tmp_path / "marker").read_text(encoding="utf-8").strip() == "9.9.9"


@pytest.mark.skipif(os.name != "posix" or not shutil.which("sh"), reason="needs a POSIX sh")
def test_bootstrap_unknown_tag_fails_before_pulling(tmp_path):
    mf = tmp_path / "modelfiles"
    mf.mkdir()
    (mf / "Modelfile.3b").write_text("FROM some-base:3b\n", encoding="utf-8")
    env = dict(os.environ, OLLAMA_MODEL="chipsutra-vlsi:99b", MODELFILE_DIR=str(mf),
               OLLAMA_BOOTSTRAP_MARKER=str(tmp_path / "marker"))
    r = subprocess.run(["sh", str(BOOTSTRAP)], env=env, capture_output=True, text=True)
    assert r.returncode == 1
    assert "Modelfile.99b" in r.stderr and "Modelfile.3b" in r.stderr
