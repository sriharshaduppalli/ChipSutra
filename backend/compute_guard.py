"""Bounded concurrency pools for LLM inference and EDA subprocesses.

Prevents multi-user traffic spikes from OOM-killing Ollama, Verilator C++ builds,
Yosys synthesis, or SymbiYosys formal runs on a single host — at $0 infrastructure cost.
"""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, Optional


class ComputeBusyError(RuntimeError):
    """Raised when a user or global compute pool exceeds capacity/wait budget."""

    def __init__(self, message: str, *, pool: str, retry_after_s: int = 15):
        super().__init__(message)
        self.pool = pool
        self.retry_after_s = retry_after_s


class _PoolState:
    def __init__(self, name: str, limit: int):
        self.name = name
        self.limit = max(1, int(limit))
        self.sem = asyncio.Semaphore(self.limit)
        self.active = 0
        self.waiting = 0
        self.completed = 0
        self.rejected = 0


_POOLS: Dict[str, _PoolState] = {}
_USER_ACTIVE: Dict[str, int] = {}


def _pool_limit(name: str) -> int:
    if name == "llm":
        return max(1, int(os.environ.get("CHIPSUTRA_MAX_CONCURRENT_LLM", "2")))
    return max(1, int(os.environ.get("CHIPSUTRA_MAX_CONCURRENT_EDA", "3")))


def _max_per_user() -> int:
    return max(1, int(os.environ.get("CHIPSUTRA_MAX_ACTIVE_JOBS_PER_USER", "2")))


def _wait_timeout_s() -> float:
    return max(0.05, float(os.environ.get("CHIPSUTRA_QUEUE_WAIT_TIMEOUT_S", "45.0")))


def _get_pool(name: str) -> _PoolState:
    want = _pool_limit(name)
    st = _POOLS.get(name)
    if st is None or (st.limit != want and st.active == 0 and st.waiting == 0):
        st = _PoolState(name, want)
        _POOLS[name] = st
    return st


def reset_compute_pools() -> None:
    """Reset pool state (used by unit tests)."""
    _POOLS.clear()
    _USER_ACTIVE.clear()


@asynccontextmanager
async def acquire_compute_slot(
    pool: str,
    *,
    user_id: Optional[str] = None,
    timeout_s: Optional[float] = None,
) -> AsyncIterator[Dict[str, int]]:
    """Acquire one slot in `llm` or `eda`, enforcing per-user fairness and queue timeout."""
    uid = (user_id or "").strip()
    per_user_cap = _max_per_user()
    if uid and _USER_ACTIVE.get(uid, 0) >= per_user_cap:
        st_rej = _get_pool(pool)
        st_rej.rejected += 1
        raise ComputeBusyError(
            f"You already have {per_user_cap} active verification job(s) running. "
            "Wait for one to finish before starting another.",
            pool=pool,
            retry_after_s=10,
        )

    st = _get_pool(pool)
    wait_budget = _wait_timeout_s() if timeout_s is None else max(0.01, float(timeout_s))
    st.waiting += 1
    if uid:
        _USER_ACTIVE[uid] = _USER_ACTIVE.get(uid, 0) + 1
    acquired = False
    try:
        try:
            await asyncio.wait_for(st.sem.acquire(), timeout=wait_budget)
            acquired = True
        except asyncio.TimeoutError as exc:
            st.rejected += 1
            raise ComputeBusyError(
                f"Compute pool '{pool}' is at capacity ({st.active}/{st.limit} active). "
                "Please retry in a few seconds.",
                pool=pool,
                retry_after_s=15,
            ) from exc
        finally:
            st.waiting = max(0, st.waiting - 1)

        st.active += 1
        yield {"active": st.active, "limit": st.limit, "waiting": st.waiting}
        st.completed += 1
    finally:
        if acquired:
            st.active = max(0, st.active - 1)
            st.sem.release()
        if uid:
            rem = _USER_ACTIVE.get(uid, 1) - 1
            if rem <= 0:
                _USER_ACTIVE.pop(uid, None)
            else:
                _USER_ACTIVE[uid] = rem


def compute_pool_status() -> Dict[str, Any]:
    """Snapshot exposed in `/api/health` for operators."""
    out: Dict[str, Any] = {"max_per_user": _max_per_user(), "pools": {}}
    for name in ("llm", "eda"):
        st = _get_pool(name)
        out["pools"][name] = {
            "limit": st.limit,
            "active": st.active,
            "waiting": st.waiting,
            "completed": st.completed,
            "rejected": st.rejected,
        }
    return out
