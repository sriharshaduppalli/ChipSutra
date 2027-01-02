"""Offline unit tests for admin-only LLM scoring & monitoring router."""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from routers.monitor_router import compute_llm_metrics, create_monitor_router  # noqa: E402


def test_compute_llm_metrics_scores_and_regression_alert():
    now = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
    docs = [
        # Healthy 7b runs
        {"model": "chipsutra-vlsi:7b", "module": "spec2rtl", "status": "done", "latency_ms": 12000, "retries": 0, "rating": 1, "created_at": (now - timedelta(hours=2)).isoformat()},
        {"model": "chipsutra-vlsi:7b", "module": "testbench", "status": "done", "latency_ms": 18000, "retries": 1, "rating": 1, "created_at": (now - timedelta(days=1)).isoformat()},
        {"model": "chipsutra-vlsi:7b", "module": "assertions", "status": "done", "latency_ms": 15000, "retries": 0, "created_at": (now - timedelta(days=2)).isoformat()},
        # Regressing 3b runs (mostly failed in last 24h)
        {"model": "chipsutra-vlsi:3b", "module": "spec2rtl", "status": "error", "latency_ms": 95000, "retries": 3, "rating": -1, "created_at": (now - timedelta(hours=3)).isoformat()},
        {"model": "chipsutra-vlsi:3b", "module": "spec2rtl", "status": "error", "latency_ms": 88000, "retries": 2, "created_at": (now - timedelta(hours=4)).isoformat()},
        {"model": "chipsutra-vlsi:3b", "module": "spec2rtl", "status": "done", "latency_ms": 22000, "retries": 1, "created_at": (now - timedelta(days=3)).isoformat()},
        # Outside window (ignored)
        {"model": "chipsutra-vlsi:3b", "module": "spec2rtl", "status": "done", "created_at": (now - timedelta(days=30)).isoformat()},
    ]

    out = compute_llm_metrics(docs, days=14, now=now)
    assert out["total_runs"] == 6
    by_m = {m["model"]: m for m in out["models"]}
    assert by_m["chipsutra-vlsi:7b"]["status"] == "healthy"
    assert by_m["chipsutra-vlsi:7b"]["health_score"] >= 85
    assert by_m["chipsutra-vlsi:3b"]["status"] == "regression"
    assert any(a["model"] == "chipsutra-vlsi:3b" and a["severity"] == "critical" for a in out["alerts"])
    assert len(out["trends"]) >= 3


def test_admin_llm_metrics_enforces_admin_role():
    class _Cursor:
        def __init__(self, items):
            self._items = items

        def sort(self, *args, **kwargs):
            return self

        async def to_list(self, n):
            return self._items[:n]

    class _Coll:
        def find(self, *args, **kwargs):
            return _Cursor([
                {"model": "chipsutra-vlsi:7b", "module": "spec2rtl", "status": "done", "created_at": datetime.now(timezone.utc).isoformat()}
            ])

    router = create_monitor_router(
        get_db=lambda: SimpleNamespace(generations=_Coll()),
        get_current_user=lambda: {"id": "u1", "role": "user"},
    )
    endpoint = next(r.endpoint for r in router.routes if getattr(r, "path", "") == "/admin/llm-metrics")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(endpoint(days=14, user={"id": "u1", "role": "user"}))
    assert exc.value.status_code == 403

    res = asyncio.run(endpoint(days=14, user={"id": "admin", "role": "admin"}))
    assert res["total_runs"] == 1
    assert res["models"][0]["model"] == "chipsutra-vlsi:7b"
