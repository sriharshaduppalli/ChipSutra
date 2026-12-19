"""Route-level behaviour of the storage / database scaling changes (no live Mongo, no network)."""
import asyncio
import io
import os

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "chipsutra_test")

import server  # noqa: E402
from fastapi import UploadFile  # noqa: E402
from test_storage_db_scaling import _Coll, _DB  # noqa: E402

USER = {"id": "u1", "email": "u@example.com"}


def _run(coro):
    return asyncio.run(coro)


class _Store:
    """In-memory stand-in for storage_provider's async API."""

    def __init__(self, fail_put=False):
        self.objs = {}
        self.fail_put = fail_put

    async def put(self, path, data, content_type="application/octet-stream"):
        if self.fail_put:
            raise RuntimeError("storage down")
        self.objs[path] = data
        return {"path": path}

    async def get(self, path):
        return self.objs[path], "application/octet-stream"

    async def delete(self, path):
        self.objs.pop(path, None)
        return True


@pytest.fixture
def env(monkeypatch):
    db = _DB(projects=_Coll([{"id": "p1", "user_id": "u1"}]))
    store = _Store()

    async def _allow(pid, uid, role="viewer"):
        return {"id": pid, "user_id": uid}

    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "require_project", _allow)
    monkeypatch.setattr(server, "aput_object", store.put)
    monkeypatch.setattr(server, "aget_object", store.get)
    monkeypatch.setattr(server, "adelete_object", store.delete)
    return SimpleEnv(db, store)


class SimpleEnv:
    def __init__(self, db, store):
        self.db, self.store = db, store


def _upload(env, name, data):
    f = UploadFile(filename=name, file=io.BytesIO(data))
    return _run(server.upload_file("p1", file=f, kind="rtl", user=USER))


# ---------------------------------------------------------------- get_project
def test_get_project_omits_file_bodies_and_previews_long_outputs(env):
    env.db.files = _Coll([
        {"id": "f1", "project_id": "p1", "is_deleted": False, "original_filename": "a.sv", "inline_content": "module a; endmodule"},
    ])
    big = "x" * (server.GEN_PREVIEW_CHARS + 500)
    env.db.generations = _Coll([
        {"id": "g1", "project_id": "p1", "created_at": "2026-01-02", "output": big},
        {"id": "g2", "project_id": "p1", "created_at": "2026-01-01", "output": "short"},
    ])
    doc = _run(server.get_project("p1", gen_limit=200, user=USER))
    assert "inline_content" not in doc["files"][0]
    g1, g2 = doc["generations"]
    assert len(g1["output"]) == server.GEN_PREVIEW_CHARS
    assert g1["output_truncated"] is True and g1["output_chars"] == len(big)
    assert g2["output"] == "short" and "output_truncated" not in g2


def test_get_project_honours_gen_limit(env):
    env.db.generations = _Coll([
        {"id": f"g{i}", "project_id": "p1", "created_at": f"2026-01-{i + 1:02d}", "output": "o"} for i in range(5)
    ])
    doc = _run(server.get_project("p1", gen_limit=2, user=USER))
    assert [g["id"] for g in doc["generations"]] == ["g4", "g3"]


# ---------------------------------------------------------------- upload policy
def test_small_rtl_upload_is_stored_and_inline(env):
    doc = _upload(env, "alu.sv", b"module alu; endmodule")
    assert doc["inline_content"] == "module alu; endmodule"
    assert doc["storage_path"] in env.store.objs


def test_waveform_upload_is_never_inline(env):
    doc = _upload(env, "wave.vcd", b"$date\n$end\n")
    assert doc["inline_content"] is None
    assert doc["storage_path"] in env.store.objs


def test_large_text_upload_is_not_inline(env, monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_INLINE_MAX_KB", "1")
    doc = _upload(env, "big.log", b"line\n" * 2000)
    assert doc["inline_content"] is None and doc["storage_path"]


def test_upload_survives_storage_outage_by_keeping_text_inline(env, monkeypatch):
    monkeypatch.setattr(server, "aput_object", _Store(fail_put=True).put)
    monkeypatch.setenv("CHIPSUTRA_INLINE_MAX_KB", "1")
    doc = _upload(env, "big.log", b"line\n" * 2000)
    assert doc["storage_path"] is None
    assert doc["inline_content"].startswith("line")  # nothing lost


# ---------------------------------------------------------------- waveform helper
def test_oversized_waveform_is_refused_without_touching_the_db(env, monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_MAX_WAVEFORM_MB", "1")
    fid, why = _run(server._store_waveform("p1", "w.vcd", b"v" * (2 * 1024 * 1024)))
    assert fid is None and "CHIPSUTRA_MAX_WAVEFORM_MB" in why
    assert env.db.files.docs == [] and env.store.objs == {}


def test_waveform_is_stored_as_a_blob_not_inline(env):
    fid, why = _run(server._store_waveform("p1", "w.vcd", b"$date\n$end\n"))
    assert why is None
    row = env.db.files.docs[0]
    assert row["id"] == fid and row["inline_content"] is None and row["storage_path"] in env.store.objs


def test_waveform_with_storage_down_and_big_is_dropped_not_inlined(env, monkeypatch):
    monkeypatch.setattr(server, "aput_object", _Store(fail_put=True).put)
    monkeypatch.setattr(server, "_WAVEFORM_INLINE_HARD_LIMIT", 10)
    fid, why = _run(server._store_waveform("p1", "w.vcd", b"v" * 100))
    assert fid is None and "unavailable" in why and env.db.files.docs == []


# ---------------------------------------------------------------- deletion / GC
def test_delete_file_reclaims_blob_and_inline(env):
    doc = _upload(env, "alu.sv", b"module alu; endmodule")
    out = _run(server.delete_file("p1", doc["id"], user=USER))
    assert out == {"ok": True}
    assert env.store.objs == {}
    row = env.db.files.docs[0]
    assert row["is_deleted"] is True and "inline_content" not in row


def test_delete_file_keeps_blob_that_evidence_still_references(env):
    doc = _upload(env, "alu.sv", b"module alu; endmodule")
    env.db.generations = _Coll([{"id": "g1", "project_id": "p1", "file_ids": [doc["id"]]}])
    _run(server.delete_file("p1", doc["id"], user=USER))
    assert doc["storage_path"] in env.store.objs  # re-verifiable evidence is preserved


def test_delete_project_purges_everything_it_owned(env):
    a = _upload(env, "a.sv", b"module a; endmodule")
    _upload(env, "w.vcd", b"$date\n$end\n")
    env.db.generations = _Coll([{"id": "g1", "project_id": "p1", "file_ids": [a["id"]]}])
    env.db.simulations = _Coll([{"id": "s1", "project_id": "p1"}])
    out = _run(server.delete_project("p1", user=USER))
    assert out["ok"] is True and out["purged"]["files"] == 2 and out["purged"]["simulations"] == 1
    assert env.store.objs == {} and env.db.files.docs == [] and env.db.generations.docs == []
    assert env.db.projects.docs == []
