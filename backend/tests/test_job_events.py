"""Durable job events: a generate must survive client disconnect.

The prior behaviour: `/generate/stream` wrapped an async generator, so a
disconnect cancelled it and the generation was marked `cancelled` after 4-5
minutes of work. These tests pin the properties that fix that.
"""
import asyncio
import json

import pytest

from job_events import (
    JobRecorder,
    TERMINAL_TYPES,
    events_after,
    format_sse,
    job_finished,
    parse_sse,
    tail_events,
)


class _Cursor:
    def __init__(self, docs):
        self._docs = docs
        self._skip = 0
        self._limit = None

    def sort(self, key, direction):
        field = key if isinstance(key, str) else key[0]
        reverse = direction < 0
        self._docs = sorted(self._docs, key=lambda d: d.get(field), reverse=reverse)
        return self

    async def to_list(self, n):
        return self._docs[:n]


class _Coll:
    def __init__(self):
        self.docs = []

    async def insert_one(self, doc):
        self.docs.append(dict(doc))

    async def find_one(self, q, proj=None, sort=None):
        rows = self._match(q)
        if sort:
            field, direction = sort[0]
            rows = sorted(rows, key=lambda d: d.get(field), reverse=direction < 0)
        return dict(rows[0]) if rows else None

    def find(self, q, proj=None):
        return _Cursor([dict(r) for r in self._match(q)])

    def _match(self, q):
        out = []
        for d in self.docs:
            ok = True
            for k, v in (q or {}).items():
                if isinstance(v, dict) and "$gt" in v:
                    if not (d.get(k) is not None and d.get(k) > v["$gt"]):
                        ok = False
                elif d.get(k) != v:
                    ok = False
            if ok:
                out.append(d)
        return out


class _DB:
    def __init__(self, *, status="streaming"):
        self.generation_events = _Coll()
        self.generations = _Coll()
        self.generations.docs.append({"id": "g1", "status": status})


def _run(coro):
    return asyncio.run(coro)


# ---------------- SSE framing ----------------
def test_parse_sse_roundtrip():
    ev = {"type": "progress", "stage": "llm", "message": "hi"}
    assert parse_sse(format_sse(ev)) == ev


def test_parse_sse_rejects_junk():
    assert parse_sse("") is None
    assert parse_sse("data: not-json\n\n") is None


# ---------------- recording ----------------
def test_recorder_assigns_monotonic_seq():
    db = _DB()

    async def scenario():
        rec = JobRecorder(db, "g1")
        await rec.record(format_sse({"type": "meta"}))
        await rec.record(format_sse({"type": "progress"}))
        await rec.record(format_sse({"type": "done"}))
        return [d["seq"] for d in db.generation_events.docs]

    assert _run(scenario()) == [1, 2, 3]


def test_recorder_marks_closed_on_terminal():
    db = _DB()

    async def scenario():
        rec = JobRecorder(db, "g1")
        await rec.record(format_sse({"type": "progress"}))
        assert rec.closed is False
        await rec.record(format_sse({"type": "done"}))
        return rec.closed

    assert _run(scenario()) is True


def test_recorder_persists_event_payload():
    db = _DB()

    async def scenario():
        rec = JobRecorder(db, "g1")
        await rec.record(format_sse({"type": "progress", "message": "building"}))
        return db.generation_events.docs[0]["event"]

    assert _run(scenario())["message"] == "building"


def test_recorder_survives_storage_failure():
    """Losing an event must never kill the generation."""
    class Boom:
        async def insert_one(self, doc):
            raise RuntimeError("mongo down")

    db = _DB()
    db.generation_events = Boom()

    async def scenario():
        rec = JobRecorder(db, "g1")
        await rec.record(format_sse({"type": "progress"}))
        return rec.seq

    assert _run(scenario()) == 1


# ---------------- replay / resume ----------------
def test_events_after_returns_only_newer():
    db = _DB()

    async def scenario():
        rec = JobRecorder(db, "g1")
        for i in range(5):
            await rec.record(format_sse({"type": "progress", "n": i}))
        return await events_after(db, "g1", after=2)

    rows = _run(scenario())
    assert [r["seq"] for r in rows] == [3, 4, 5]


def test_resume_delivers_everything_missed():
    """The core durability property: a reconnect loses nothing."""
    db = _DB(status="done")

    async def scenario():
        rec = JobRecorder(db, "g1")
        rec.seq = 0
        await rec.record(format_sse({"type": "meta"}))
        await rec.record(format_sse({"type": "progress", "n": 1}))   # client saw up to 2
        await rec.record(format_sse({"type": "progress", "n": 2}))
        await rec.record(format_sse({"type": "done"}))
        return [e async for e in tail_events(db, "g1", after=2, poll_s=0.01)]

    got = _run(scenario())
    assert [e["seq"] for e in got] == [3, 4]
    assert got[-1]["type"] == "done"


def test_tail_stops_on_terminal_event():
    db = _DB(status="done")

    async def scenario():
        rec = JobRecorder(db, "g1")
        await rec.record(format_sse({"type": "done"}))
        return [e async for e in tail_events(db, "g1", after=0, poll_s=0.01)]

    assert len(_run(scenario())) == 1


def test_tail_returns_when_job_already_finished():
    """No terminal event recorded, but the generation is done: stop, don't hang."""
    db = _DB(status="done")

    async def scenario():
        return [e async for e in tail_events(db, "g1", after=0, poll_s=0.01)]

    assert _run(scenario()) == []


def test_tail_times_out_instead_of_hanging_forever():
    db = _DB(status="streaming")

    async def scenario():
        return [
            e
            async for e in tail_events(db, "g1", after=0, idle_timeout_s=0.05, poll_s=0.01)
        ]

    got = _run(scenario())
    assert got and got[-1]["type"] == "error"
    assert got[-1]["error"] == "stream_idle_timeout"


def test_job_finished_reads_status():
    done = _DB(status="done")
    running = _DB(status="streaming")
    assert _run(job_finished(done, "g1")) is True
    assert _run(job_finished(running, "g1")) is False


def test_terminal_types_cover_all_endings():
    assert {"done", "error", "cancelled"} <= TERMINAL_TYPES
