"""Durable job events: a generate survives client disconnect.

The problem
-----------
`/generate/stream` is a `StreamingResponse` wrapping an async generator. When the
client disconnects (laptop sleep, flaky wifi, closed tab) the generator is
cancelled, the generation is marked `cancelled`, and every token of work — plus
the mutation evidence that follows it — is discarded. A generate takes 4-5
minutes, so this loses real work routinely.

The approach
------------
Decouple producing events from delivering them:

  producer  -> append_event()  -> Mongo (generation_events)
                                 ^
  consumer  -> tail_events()   ---  (SSE, resumes at last seen seq)

The producer keeps running after the client leaves. A reconnecting client asks
for `?after=<seq>` and receives everything it missed, so the work is never lost
and the client sees a continuous stream.

Sequence numbers are per-generation and monotonic. `close_job()` writes a
terminal marker so a tail can stop instead of polling forever.

This is deliberately storage-backed rather than in-process: with more than one
worker, an in-memory buffer would only be visible to the process that owns it.
"""
from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Dict, List, Optional

from core.timeutil import now_iso as _now

# Terminal event types — a tail stops once it sees one of these.
TERMINAL_TYPES = frozenset({"done", "error", "cancelled"})

# How long a tail waits between polls of the event log.
POLL_INTERVAL_S = 0.25
# Give up tailing after this long with no new events and no terminal marker.
IDLE_TIMEOUT_S = 900.0
# Retain durable SSE event rows for 7 days by default (MongoDB TTL index on `expires_at`).
EVENT_RETENTION_DAYS = max(1, int(os.environ.get("CHIPSUTRA_EVENT_RETENTION_DAYS", "7")))


def _as_event(raw: Any) -> Optional[Dict[str, Any]]:
    if isinstance(raw, dict):
        return raw
    return None


def parse_sse(payload: str) -> Optional[Dict[str, Any]]:
    """Turn a raw SSE frame (`data: {...}\\n\\n`) into the event dict."""
    text = (payload or "").strip()
    if not text:
        return None
    if text.startswith("data:"):
        text = text[5:].strip()
    try:
        return _as_event(json.loads(text))
    except Exception:
        return None


def format_sse(event: Dict[str, Any]) -> str:
    return "data: " + json.dumps(event) + "\n\n"


async def append_event(db, gen_id: str, event: Dict[str, Any], *, seq: int) -> None:
    """Persist one event with a BSON UTC `expires_at` date for MongoDB TTL cleanup."""
    try:
        now_dt = datetime.now(timezone.utc)
        await db.generation_events.insert_one(
            {
                "generation_id": gen_id,
                "seq": int(seq),
                "event": event,
                "type": event.get("type"),
                "created_at": now_dt.isoformat(),
                "expires_at": now_dt + timedelta(days=EVENT_RETENTION_DAYS),
            }
        )
    except Exception:
        # Losing an event must not kill the generation. The generation doc still
        # carries the final output and status.
        pass


async def _max_seq(db, gen_id: str) -> int:
    doc = await db.generation_events.find_one(
        {"generation_id": gen_id},
        {"seq": 1, "_id": 0},
        sort=[("seq", -1)],
    )
    return int((doc or {}).get("seq") or 0)


async def events_after(db, gen_id: str, after: int = 0, limit: int = 500) -> List[Dict[str, Any]]:
    """Ordered events with seq > after."""
    docs = (
        await db.generation_events.find(
            {"generation_id": gen_id, "seq": {"$gt": int(after)}},
            {"_id": 0, "seq": 1, "event": 1},
        )
        .sort("seq", 1)
        .to_list(limit)
    )
    return [{"seq": d.get("seq"), "event": d.get("event") or {}} for d in docs]


async def job_finished(db, gen_id: str) -> bool:
    """True when the generation reached a terminal status."""
    doc = await db.generations.find_one({"id": gen_id}, {"_id": 0, "status": 1})
    return str((doc or {}).get("status") or "").lower() in (
        "done", "error", "cancelled",
    )


async def tail_events(
    db,
    gen_id: str,
    *,
    after: int = 0,
    idle_timeout_s: float = IDLE_TIMEOUT_S,
    poll_s: float = POLL_INTERVAL_S,
) -> AsyncIterator[Dict[str, Any]]:
    """Yield buffered events, then live ones, until the job finishes.

    Safe to call from multiple consumers: it only reads.
    """
    seq = int(after)
    loops_without_data = 0
    max_idle_loops = max(1, int(idle_timeout_s / max(poll_s, 0.05)))

    while True:
        batch = await events_after(db, gen_id, seq)
        if batch:
            loops_without_data = 0
            for row in batch:
                seq = int(row["seq"])
                ev = row["event"]
                yield {"seq": seq, **ev}
                if ev.get("type") in TERMINAL_TYPES:
                    return
            continue

        loops_without_data += 1
        if loops_without_data > max_idle_loops:
            yield {
                "type": "error",
                "error": "stream_idle_timeout",
                "message": "No events for a long time; the job may have been interrupted.",
            }
            return
        if await job_finished(db, gen_id):
            # Terminal status already recorded; nothing more is coming.
            return
        await asyncio.sleep(poll_s)


def _coalesce_window_s() -> float:
    """How long consecutive `delta` token frames are merged before one write.

    A generate streams hundreds of tiny `delta` frames. One Mongo insert per frame
    costs ~15-30x more write IOPS than the viewer can perceive, so frames are merged
    into one row per window. 0 disables merging (one row per frame).
    """
    try:
        ms = float(os.environ.get("CHIPSUTRA_EVENT_COALESCE_MS", "200"))
    except ValueError:
        ms = 200.0
    return max(0.0, ms) / 1000.0


# Flush early if merged text grows past this, whatever the window says.
COALESCE_MAX_CHARS = 4000


class JobRecorder:
    """Assigns sequence numbers and persists each event as it is produced.

    Consecutive `delta` frames are merged into one stored event (see
    `_coalesce_window_s`). Order is preserved: any other frame flushes the pending
    text first, so a reader never sees a `progress` frame before text that was
    produced ahead of it. A stalled producer cannot strand text, because a timer
    flushes the buffer when the window elapses with no further frames.
    """

    def __init__(self, db, gen_id: str, *, start_seq: int = 0, coalesce_s: Optional[float] = None):
        self.db = db
        self.gen_id = gen_id
        self.seq = int(start_seq)
        self.closed = False
        self._window = _coalesce_window_s() if coalesce_s is None else max(0.0, float(coalesce_s))
        self._pending: List[str] = []
        self._pending_chars = 0
        self._timer: Optional[asyncio.TimerHandle] = None
        self._lock = asyncio.Lock()

    async def _write(self, ev: Dict[str, Any]) -> None:
        self.seq += 1
        await append_event(self.db, self.gen_id, ev, seq=self.seq)

    async def _flush_locked(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if not self._pending:
            return
        text = "".join(self._pending)
        self._pending = []
        self._pending_chars = 0
        await self._write({"type": "delta", "content": text})

    async def flush(self) -> None:
        """Persist any buffered token text now. Safe to call repeatedly."""
        async with self._lock:
            await self._flush_locked()

    def _arm_timer(self) -> None:
        if self._timer is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._timer = loop.call_later(self._window, lambda: asyncio.ensure_future(self._timer_flush()))

    async def _timer_flush(self) -> None:
        self._timer = None
        await self.flush()

    async def record(self, payload: str) -> Optional[Dict[str, Any]]:
        ev = parse_sse(payload)
        if ev is None:
            return None
        async with self._lock:
            if self._window > 0 and ev.get("type") == "delta" and isinstance(ev.get("content"), str):
                self._pending.append(ev["content"])
                self._pending_chars += len(ev["content"])
                if self._pending_chars >= COALESCE_MAX_CHARS:
                    await self._flush_locked()
                else:
                    self._arm_timer()
                return ev
            await self._flush_locked()
            await self._write(ev)
            if ev.get("type") in TERMINAL_TYPES:
                self.closed = True
        return ev
