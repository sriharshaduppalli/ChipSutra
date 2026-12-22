"""Storage and database scaling: what the server stores where, and how it is reclaimed.

Covers token-event coalescing, the inline/blob policy, the S3 backend, missing indexes,
and retention / blob garbage collection.
"""
import asyncio
from types import SimpleNamespace

import pytest

import retention
import storage_policy
import storage_provider
from db_indexes import INDEXES, ensure_indexes
from job_events import COALESCE_MAX_CHARS, JobRecorder, TERMINAL_TYPES, format_sse


def _run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Minimal async Mongo fake
# ---------------------------------------------------------------------------
class _Cursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, key, direction=1):
        field = key if isinstance(key, str) else key[0][0]
        rev = direction < 0
        self._docs = sorted(self._docs, key=lambda d: d.get(field) or "", reverse=rev)
        return self

    async def to_list(self, n):
        return [dict(d) for d in self._docs[:n]]


def _matches(doc, q):
    for k, v in (q or {}).items():
        if isinstance(v, dict) and "$in" in v:
            if doc.get(k) not in v["$in"]:
                return False
        elif isinstance(v, dict) and "$ne" in v:
            if doc.get(k) == v["$ne"]:
                return False
        elif isinstance(v, dict) and "$gt" in v:
            if not (doc.get(k) is not None and doc.get(k) > v["$gt"]):
                return False
        elif isinstance(doc.get(k), list) and not isinstance(v, list):
            if v not in doc[k]:
                return False
        elif doc.get(k) != v:
            return False
    return True


class _Coll:
    def __init__(self, docs=None):
        self.docs = [dict(d) for d in (docs or [])]
        self.indexes = []

    async def insert_one(self, doc):
        self.docs.append(dict(doc))

    async def find_one(self, q, proj=None, sort=None):
        rows = [d for d in self.docs if _matches(d, q)]
        return dict(rows[0]) if rows else None

    def find(self, q, proj=None):
        rows = [dict(d) for d in self.docs if _matches(d, q)]
        for field, keep in (proj or {}).items():
            if keep == 0 and field != "_id":  # exclusion projection
                for r in rows:
                    r.pop(field, None)
        return _Cursor(rows)

    async def update_one(self, q, upd):
        for d in self.docs:
            if _matches(d, q):
                for k, v in (upd.get("$set") or {}).items():
                    d[k] = v
                for k in (upd.get("$unset") or {}):
                    d.pop(k, None)
                return

    async def delete_one(self, q):
        for i, d in enumerate(self.docs):
            if _matches(d, q):
                del self.docs[i]
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)

    async def delete_many(self, q):
        keep = [d for d in self.docs if not _matches(d, q)]
        n = len(self.docs) - len(keep)
        self.docs = keep
        return SimpleNamespace(deleted_count=n)

    async def distinct(self, field):
        return sorted({d.get(field) for d in self.docs if d.get(field) is not None})

    async def create_index(self, keys, **opts):
        self.indexes.append((keys, opts))


class _DB:
    def __init__(self, **colls):
        names = [
            "files", "generations", "simulations", "regressions", "coverage_runs", "synth_runs",
            "formal_runs", "cdc_runs", "sta_runs", "cocotb_runs", "lab_runs", "comments",
            "generation_events", "projects", "users", "workspaces", "orgs",
        ]
        for n in names:
            setattr(self, n, colls.get(n) or _Coll())


# ---------------------------------------------------------------------------
# 1. Token-event coalescing
# ---------------------------------------------------------------------------
class _EventDB:
    def __init__(self):
        self.generation_events = _Coll()


def _events(db):
    return [d["event"] for d in sorted(db.generation_events.docs, key=lambda d: d["seq"])]


def test_deltas_are_merged_into_one_row():
    db = _EventDB()

    async def scenario():
        rec = JobRecorder(db, "g1", coalesce_s=5.0)
        for t in ("module ", "counter", " (", "input clk"):
            await rec.record(format_sse({"type": "delta", "content": t}))
        await rec.record(format_sse({"type": "done"}))

    _run(scenario())
    evs = _events(db)
    assert [e["type"] for e in evs] == ["delta", "done"]
    assert evs[0]["content"] == "module counter (input clk"


def test_order_is_preserved_around_non_delta_frames():
    db = _EventDB()

    async def scenario():
        rec = JobRecorder(db, "g1", coalesce_s=5.0)
        await rec.record(format_sse({"type": "delta", "content": "A"}))
        await rec.record(format_sse({"type": "progress", "stage": "lint"}))
        await rec.record(format_sse({"type": "delta", "content": "B"}))
        await rec.record(format_sse({"type": "done"}))

    _run(scenario())
    seq = [(e["type"], e.get("content") or e.get("stage")) for e in _events(db)]
    assert seq == [("delta", "A"), ("progress", "lint"), ("delta", "B"), ("done", None)]


def test_write_count_is_far_below_frame_count():
    db = _EventDB()

    async def scenario():
        rec = JobRecorder(db, "g1", coalesce_s=5.0)
        for i in range(500):
            await rec.record(format_sse({"type": "delta", "content": f"t{i} "}))
        await rec.record(format_sse({"type": "done"}))

    _run(scenario())
    # 500 frames -> a handful of rows (size-based flushes plus the terminal marker).
    assert len(db.generation_events.docs) <= 10


def test_stalled_producer_does_not_strand_buffered_text():
    db = _EventDB()

    async def scenario():
        rec = JobRecorder(db, "g1", coalesce_s=0.05)
        await rec.record(format_sse({"type": "delta", "content": "partial"}))
        assert db.generation_events.docs == []  # still buffered
        await asyncio.sleep(0.2)  # producer stalls (slow model), timer fires

    _run(scenario())
    assert _events(db) == [{"type": "delta", "content": "partial"}]


def test_flush_persists_pending_text_and_is_idempotent():
    db = _EventDB()

    async def scenario():
        rec = JobRecorder(db, "g1", coalesce_s=5.0)
        await rec.record(format_sse({"type": "delta", "content": "x"}))
        await rec.flush()
        await rec.flush()

    _run(scenario())
    assert len(db.generation_events.docs) == 1


def test_size_threshold_flushes_early():
    db = _EventDB()

    async def scenario():
        rec = JobRecorder(db, "g1", coalesce_s=60.0)
        await rec.record(format_sse({"type": "delta", "content": "z" * (COALESCE_MAX_CHARS + 1)}))

    _run(scenario())
    assert len(db.generation_events.docs) == 1


def test_coalescing_can_be_disabled():
    db = _EventDB()

    async def scenario():
        rec = JobRecorder(db, "g1", coalesce_s=0)
        await rec.record(format_sse({"type": "delta", "content": "a"}))
        await rec.record(format_sse({"type": "delta", "content": "b"}))

    _run(scenario())
    assert len(db.generation_events.docs) == 2


def test_terminal_marker_still_closes_the_recorder():
    db = _EventDB()

    async def scenario():
        rec = JobRecorder(db, "g1", coalesce_s=5.0)
        await rec.record(format_sse({"type": "delta", "content": "a"}))
        await rec.record(format_sse({"type": "error", "error": "boom"}))
        return rec.closed

    assert _run(scenario()) is True
    assert "error" in TERMINAL_TYPES


# ---------------------------------------------------------------------------
# 2. Inline vs blob policy
# ---------------------------------------------------------------------------
def test_small_rtl_stays_inline():
    assert storage_policy.inline_text_for("sv", "module m; endmodule", stored=True) == "module m; endmodule"


def test_large_text_is_not_inlined_when_stored(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_INLINE_MAX_KB", "1")
    assert storage_policy.inline_text_for("log", "x" * 5000, stored=True) is None


def test_waveforms_never_inline_when_stored():
    assert storage_policy.inline_text_for("vcd", "$date\n$end\n", stored=True) is None
    assert storage_policy.inline_text_for("fst", "abc", stored=True) is None


def test_everything_is_kept_inline_when_storage_failed(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_INLINE_MAX_KB", "1")
    assert storage_policy.inline_text_for("vcd", "y" * 5000, stored=False) == "y" * 5000


def test_none_text_stays_none():
    assert storage_policy.inline_text_for("sv", None, stored=True) is None


def test_waveform_cap(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_MAX_WAVEFORM_MB", "1")
    assert storage_policy.waveform_too_large(2 * 1024 * 1024) is True
    assert storage_policy.waveform_too_large(512 * 1024) is False
    monkeypatch.setenv("CHIPSUTRA_MAX_WAVEFORM_MB", "0")  # 0 = unlimited
    assert storage_policy.waveform_too_large(10**9) is False


def test_bad_env_values_fall_back_to_defaults(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_MAX_WAVEFORM_MB", "lots")
    assert storage_policy.max_waveform_bytes() == 64 * 1024 * 1024


# ---------------------------------------------------------------------------
# 3. S3-compatible storage backend
# ---------------------------------------------------------------------------
class _FakeS3:
    def __init__(self):
        self.objs = {}
        self.calls = []

    def put_object(self, Bucket, Key, Body, ContentType):
        self.calls.append(("put", Bucket, Key))
        self.objs[(Bucket, Key)] = (Body, ContentType)

    def get_object(self, Bucket, Key):
        self.calls.append(("get", Bucket, Key))
        if (Bucket, Key) not in self.objs:
            err = Exception("missing")
            err.response = {"Error": {"Code": "NoSuchKey"}}
            raise err
        body, ct = self.objs[(Bucket, Key)]
        return {"Body": SimpleNamespace(read=lambda: body), "ContentType": ct}

    def delete_object(self, Bucket, Key):
        self.calls.append(("delete", Bucket, Key))
        self.objs.pop((Bucket, Key), None)


@pytest.fixture
def s3(monkeypatch):
    fake = _FakeS3()
    monkeypatch.setattr(storage_provider, "_active_mode", "s3")
    monkeypatch.setattr(storage_provider, "_s3_client", fake)
    monkeypatch.setattr(storage_provider, "S3_BUCKET", "bkt")
    monkeypatch.setattr(storage_provider, "S3_PREFIX", "cs")
    return fake


def test_s3_roundtrip_uses_prefix(s3):
    assert storage_provider.storage_mode() == "s3"
    storage_provider.put_object("app/projects/p1/f.vcd", b"$date", "text/plain")
    assert ("bkt", "cs/app/projects/p1/f.vcd") in s3.objs
    data, ct = storage_provider.get_object("app/projects/p1/f.vcd")
    assert data == b"$date" and ct == "text/plain"


def test_s3_missing_key_raises_filenotfound(s3):
    with pytest.raises(FileNotFoundError):
        storage_provider.get_object("app/nothing.sv")


def test_s3_delete_is_idempotent(s3):
    storage_provider.put_object("a/b.sv", b"x")
    assert storage_provider.delete_object("a/b.sv") is True
    assert storage_provider.delete_object("a/b.sv") is True
    assert ("bkt", "cs/a/b.sv") not in s3.objs


@pytest.mark.parametrize("bad", ["../x", "a/../../x", "/abs", "C:/win", "a\x00b", ""])
def test_s3_rejects_traversal_keys(s3, bad):
    with pytest.raises(ValueError):
        storage_provider.put_object(bad, b"x")


def test_s3_without_bucket_refuses_to_start(monkeypatch):
    monkeypatch.setattr(storage_provider, "_active_mode", None)
    monkeypatch.setattr(storage_provider, "_s3_client", None)
    monkeypatch.setattr(storage_provider, "S3_BUCKET", "")
    monkeypatch.setattr(storage_provider, "STORAGE_MODE", "s3")
    with pytest.raises(RuntimeError):
        storage_provider.init_storage()


def test_local_delete_and_async_wrappers(monkeypatch, tmp_path):
    monkeypatch.setattr(storage_provider, "LOCAL_ROOT", tmp_path.resolve())
    monkeypatch.setattr(storage_provider, "_active_mode", "local")

    async def scenario():
        await storage_provider.aput_object("p/one.sv", b"module m; endmodule")
        data, _ = await storage_provider.aget_object("p/one.sv")
        assert data.startswith(b"module")
        assert await storage_provider.adelete_object("p/one.sv") is True
        assert await storage_provider.adelete_object("p/one.sv") is True  # already gone
        with pytest.raises(FileNotFoundError):
            await storage_provider.aget_object("p/one.sv")

    _run(scenario())


# ---------------------------------------------------------------------------
# 4. Indexes
# ---------------------------------------------------------------------------
def test_id_lookup_indexes_exist_for_hot_collections():
    wanted = {"projects", "files", "generations", "simulations"}
    have = {c for c, keys, _ in INDEXES if keys == [("id", 1)]}
    assert wanted <= have


def test_ensure_indexes_creates_all():
    db = _DB()
    out = _run(ensure_indexes(db))
    assert out["failed"] == []
    assert out["created"] == len(INDEXES)
    assert ([("id", 1)], {"unique": True}) in db.generations.indexes


def test_index_failure_does_not_abort_startup():
    db = _DB()

    async def boom(keys, **opts):
        raise RuntimeError("duplicate key")

    db.files.create_index = boom
    out = _run(ensure_indexes(db))
    assert len(out["failed"]) >= 1
    assert out["created"] == len(INDEXES) - len(out["failed"])


def test_create_index_retries_transient_contention(monkeypatch):
    from db_indexes import create_index_safe

    class _Aborted(RuntimeError):
        code = 112

    calls = {"n": 0}

    class _FlakyColl:
        async def create_index(self, keys, **opts):
            calls["n"] += 1
            if calls["n"] < 3:
                raise _Aborted("Aborted due to cross-transaction contention")
            return "ok"

    async def _no_sleep(_):
        return None

    monkeypatch.setattr("db_indexes.asyncio.sleep", _no_sleep)
    assert _run(create_index_safe(_FlakyColl(), "email", unique=True)) == "ok"
    assert calls["n"] == 3


# ---------------------------------------------------------------------------
# 5. Retention and blob GC
# ---------------------------------------------------------------------------
class _Blobs:
    def __init__(self):
        self.deleted = []

    async def __call__(self, path):
        self.deleted.append(path)
        return True


def test_unreferenced_file_blob_is_deleted_and_inline_dropped():
    f = {"id": "f1", "project_id": "p", "storage_path": "app/p/f1.sv", "inline_content": "module m; endmodule"}
    db = _DB(files=_Coll([f]))
    blobs = _Blobs()
    out = _run(retention.purge_file(db, f, blobs))
    assert out["blob_deleted"] is True and out["inline_dropped"] is True
    assert blobs.deleted == ["app/p/f1.sv"]
    assert "inline_content" not in db.files.docs[0]


def test_blob_referenced_by_a_generation_is_kept():
    f = {"id": "f1", "project_id": "p", "storage_path": "app/p/f1.sv", "inline_content": None}
    db = _DB(files=_Coll([f]), generations=_Coll([{"id": "g1", "project_id": "p", "file_ids": ["f1"]}]))
    blobs = _Blobs()
    out = _run(retention.purge_file(db, f, blobs))
    assert out["blob_deleted"] is False and out["kept_reason"] == "referenced_by_evidence"
    assert blobs.deleted == []


def test_blob_referenced_by_a_simulation_is_kept():
    f = {"id": "f1", "project_id": "p", "storage_path": "app/p/f1.sv"}
    db = _DB(files=_Coll([f]), simulations=_Coll([{"id": "s1", "project_id": "p", "file_ids": ["f1"]}]))
    out = _run(retention.purge_file(db, f, _Blobs()))
    assert out["blob_deleted"] is False


def test_blob_delete_failure_is_reported_not_raised():
    f = {"id": "f1", "project_id": "p", "storage_path": "x"}
    db = _DB(files=_Coll([f]))

    async def boom(path):
        raise RuntimeError("s3 down")

    out = _run(retention.purge_file(db, f, boom))
    assert out["blob_deleted"] is False and "delete_failed" in out["kept_reason"]


def test_purge_project_removes_children_and_blobs():
    db = _DB(
        files=_Coll([
            {"id": "f1", "project_id": "p", "storage_path": "a/f1.sv"},
            {"id": "f2", "project_id": "p", "storage_path": "a/f2.vcd"},
            {"id": "other", "project_id": "q", "storage_path": "a/other.sv"},
        ]),
        generations=_Coll([{"id": "g1", "project_id": "p", "file_ids": ["f1"]}, {"id": "g2", "project_id": "q"}]),
        simulations=_Coll([{"id": "s1", "project_id": "p", "file_ids": ["f1"]}]),
        generation_events=_Coll([{"generation_id": "g1", "seq": 1}, {"generation_id": "g2", "seq": 1}]),
        comments=_Coll([{"generation_id": "g1"}]),
    )
    blobs = _Blobs()
    counts = _run(retention.purge_project(db, "p", blobs))
    assert sorted(blobs.deleted) == ["a/f1.sv", "a/f2.vcd"]  # other project's blob untouched
    assert counts["generations"] == 1 and counts["simulations"] == 1 and counts["files"] == 2
    assert [d["id"] for d in db.files.docs] == ["other"]
    assert [d["id"] for d in db.generations.docs] == ["g2"]
    assert len(db.generation_events.docs) == 1 and db.comments.docs == []


def _runs(n, pid="p", pinned_idx=()):
    return [
        {"id": f"s{i}", "project_id": pid, "created_at": f"2026-01-{i + 1:02d}", "pinned": i in pinned_idx}
        for i in range(n)
    ]


def test_prune_runs_is_off_by_default(monkeypatch):
    monkeypatch.delenv("CHIPSUTRA_RUN_HISTORY_KEEP", raising=False)
    db = _DB(simulations=_Coll(_runs(10)))
    assert _run(retention.prune_runs(db)) == {}
    assert len(db.simulations.docs) == 10


def test_prune_runs_keeps_newest_per_project():
    db = _DB(simulations=_Coll(_runs(10) + _runs(3, pid="q")))
    out = _run(retention.prune_runs(db, keep=4))
    assert out == {"simulations": 6}
    p_ids = sorted(d["id"] for d in db.simulations.docs if d["project_id"] == "p")
    assert p_ids == ["s6", "s7", "s8", "s9"]  # the four newest
    assert len([d for d in db.simulations.docs if d["project_id"] == "q"]) == 3  # under the cap


def test_prune_runs_never_deletes_pinned():
    db = _DB(simulations=_Coll(_runs(8, pinned_idx=(0, 1))))
    _run(retention.prune_runs(db, keep=2))
    ids = {d["id"] for d in db.simulations.docs}
    assert {"s0", "s1"} <= ids  # pinned survive although they are the oldest


def test_run_history_keep_bad_value_is_zero(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_RUN_HISTORY_KEEP", "many")
    assert retention.run_history_keep() == 0
