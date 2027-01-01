"""Offline checks for the IP & Chiplet Templates gallery and starter packs."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import os

os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27017")
os.environ.setdefault("DB_NAME", "chipsutra_test")
import server  # noqa: E402


class _FakeColl:
    def __init__(self):
        self.docs = []

    async def insert_one(self, doc):
        self.docs.append(dict(doc))
        return SimpleNamespace(inserted_id=doc.get("id"))

    async def find_one(self, query, proj=None):
        for d in self.docs:
            if all(d.get(k) == v for k, v in query.items() if not isinstance(v, dict)):
                return dict(d)
        return None


def test_public_templates_schema_and_verified_files_exist():
    items = [server._public_template(t) for t in server.CHIPLET_TEMPLATES]
    assert len(items) >= 14
    ids = {t["id"] for t in items}
    assert {"golden-counter", "golden-sync-fifo", "golden-axi-lite-slave", "mas-axis-skid-buf", "ucie-basic"} <= ids

    verified = [t for t in server.CHIPLET_TEMPLATES if t.get("tier") == "verified"]
    prompt_only = [t for t in server.CHIPLET_TEMPLATES if t.get("tier") == "prompt_only"]
    assert len(verified) >= 8
    assert len(prompt_only) >= 6

    for raw in verified:
        pub = server._public_template(raw)
        assert pub["has_starter"] is True
        assert pub["starter_count"] == len(raw["starter_files"])
        assert "starter_files" not in pub
        for entry in raw["starter_files"]:
            path = server._resolve_template_file(entry)
            assert path is not None and path.is_file(), f"Missing starter file {entry} for {raw['id']}"
            assert path.stat().st_size > 0


def test_resolve_template_file_rejects_traversal():
    assert server._resolve_template_file({"source": "golden", "name": "../server.py"}) is None
    assert server._resolve_template_file({"source": "mas", "name": "..\\README.md"}) is None
    assert server._resolve_template_file({"source": "unknown", "name": "counter.sv"}) is None


def test_instantiate_template_creates_project_and_files(monkeypatch):
    fake_projects = _FakeColl()
    fake_files = _FakeColl()
    fake_db = SimpleNamespace(projects=fake_projects, files=fake_files)
    monkeypatch.setattr(server, "db", fake_db)
    monkeypatch.setattr(server, "put_object", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("offline")))

    user = {"id": "u-test", "email": "test@example.com"}

    res = asyncio.run(server.instantiate_template("golden-counter", None, user=user))
    assert res["project"]["user_id"] == "u-test"
    assert res["project"]["name"] == "4-bit Synchronous Counter"
    assert len(res["files"]) == 2
    assert {f["original_filename"] for f in res["files"]} == {"counter.sv", "counter_class_sv_tb.sv"}
    assert len(fake_projects.docs) == 1
    assert len(fake_files.docs) == 2

    with pytest.raises(HTTPException) as exc_po:
        asyncio.run(server.instantiate_template("ucie-basic", None, user=user))
    assert exc_po.value.status_code == 400

    with pytest.raises(HTTPException) as exc_404:
        asyncio.run(server.instantiate_template("does-not-exist", None, user=user))
    assert exc_404.value.status_code == 404
