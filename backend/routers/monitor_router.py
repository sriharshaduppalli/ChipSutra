"""Admin-only LLM scoring & performance monitoring router.

Aggregates existing `db.generations` records (zero extra infrastructure or cost)
into per-model health scores, daily trends, latency percentiles, module
breakdowns, HITL feedback ratios, and regression alerts.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query


def _percentile(values: List[float], p: float) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(s[idx], 1)


def _parse_iso(ts: Any) -> Optional[datetime]:
    if isinstance(ts, datetime):
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    if not ts or not isinstance(ts, str):
        return None
    raw = ts.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _latency_ms(doc: dict) -> Optional[float]:
    for key in ("latency_ms", "duration_ms", "elapsed_ms"):
        val = doc.get(key)
        if isinstance(val, (int, float)) and val >= 0:
            return float(val)
    secs = doc.get("duration_s") or doc.get("elapsed_s")
    if isinstance(secs, (int, float)) and secs >= 0:
        return float(secs) * 1000.0
    return None


def _is_success(doc: dict) -> bool:
    status = str(doc.get("status") or "").lower()
    if status in ("done", "pass", "passed", "ok", "success"):
        return True
    if status in ("error", "failed", "fail", "timeout"):
        return False
    out = doc.get("output") or ""
    return bool(str(out).strip())


def _is_lint_pass(doc: dict) -> Optional[bool]:
    if isinstance(doc.get("lint_ok"), bool):
        return doc["lint_ok"]
    gates = doc.get("gates") or doc.get("rtl_gates")
    if isinstance(gates, dict) and isinstance(gates.get("lint_ok"), bool):
        return gates["lint_ok"]
    return None


def _health_score(
    *,
    success_rate: float,
    upvote_ratio: Optional[float],
    avg_retries: float,
    p95_ms: Optional[float],
) -> int:
    # Weighted 0-100 health score (honest defaults when optional fields are absent).
    score = success_rate * 60.0
    score += (upvote_ratio if upvote_ratio is not None else 0.8) * 20.0
    retry_penalty = min(10.0, max(0.0, avg_retries) * 3.0)
    score += 10.0 - retry_penalty
    if p95_ms is None:
        score += 8.0
    elif p95_ms <= 30_000:
        score += 10.0
    elif p95_ms <= 60_000:
        score += 7.0
    elif p95_ms <= 90_000:
        score += 4.0
    else:
        score += 1.0
    return int(round(max(0.0, min(100.0, score))))


def compute_llm_metrics(
    docs: List[dict],
    *,
    days: int = 14,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Aggregate generation documents into visual monitoring & alert payloads."""
    ref_now = now or datetime.now(timezone.utc)
    cutoff = ref_now - timedelta(days=days)
    recent_cutoff = ref_now - timedelta(days=1)

    by_model: Dict[str, List[dict]] = defaultdict(list)
    by_day_model: Dict[str, Dict[str, List[dict]]] = defaultdict(lambda: defaultdict(list))
    by_module: Dict[str, List[dict]] = defaultdict(list)
    status_counts: Dict[str, int] = defaultdict(int)

    kept = 0
    for d in docs:
        dt = _parse_iso(d.get("created_at") or d.get("timestamp"))
        if dt is not None and dt < cutoff:
            continue
        kept += 1
        model = str(d.get("model") or d.get("model_name") or "unknown").strip() or "unknown"
        module = str(d.get("module") or "unknown").strip() or "unknown"
        status = str(d.get("status") or ("done" if _is_success(d) else "error")).lower()
        by_model[model].append(d)
        by_module[module].append(d)
        status_counts[status] += 1
        if dt is not None:
            by_day_model[dt.strftime("%Y-%m-%d")][model].append(d)

    models_out: List[dict] = []
    alerts: List[dict] = []

    for model, mdocs in sorted(by_model.items(), key=lambda kv: -len(kv[1])):
        total = len(mdocs)
        ok_count = sum(1 for d in mdocs if _is_success(d))
        success_rate = ok_count / total if total else 0.0

        lint_vals = [v for d in mdocs if (v := _is_lint_pass(d)) is not None]
        lint_pass_rate = round(sum(lint_vals) / len(lint_vals) * 100.0, 1) if lint_vals else None

        latencies = [v for d in mdocs if (v := _latency_ms(d)) is not None]
        p50 = _percentile(latencies, 50)
        p95 = _percentile(latencies, 95)

        retries = [float(d.get("retries") or d.get("repair_attempts") or 0) for d in mdocs]
        avg_retries = sum(retries) / len(retries) if retries else 0.0

        up = sum(1 for d in mdocs if d.get("rating") == 1 or d.get("feedback_rating") == 1)
        down = sum(1 for d in mdocs if d.get("rating") == -1 or d.get("feedback_rating") == -1)
        upvote_ratio = (up / (up + down)) if (up + down) > 0 else None

        score = _health_score(
            success_rate=success_rate,
            upvote_ratio=upvote_ratio,
            avg_retries=avg_retries,
            p95_ms=p95,
        )

        # Recent 24h vs period baseline drop detection.
        recent_docs = [
            d for d in mdocs
            if (dt := _parse_iso(d.get("created_at") or d.get("timestamp"))) is not None and dt >= recent_cutoff
        ]
        recent_rate = (sum(1 for d in recent_docs if _is_success(d)) / len(recent_docs)) if recent_docs else None

        if total < 3:
            status = "insufficient_data"
        elif success_rate < 0.70 or (recent_rate is not None and len(recent_docs) >= 3 and (success_rate - recent_rate) > 0.15):
            status = "regression"
        elif score < 80 or (upvote_ratio is not None and upvote_ratio < 0.70) or avg_retries > 2.0:
            status = "degraded"
        else:
            status = "healthy"

        if status == "regression":
            reason = (
                f"24h success dropped to {recent_rate * 100:.0f}% vs {success_rate * 100:.0f}% baseline"
                if (recent_rate is not None and len(recent_docs) >= 3 and (success_rate - recent_rate) > 0.15)
                else f"Success rate below 70% ({success_rate * 100:.1f}% across {total} runs)"
            )
            alerts.append({"severity": "critical", "model": model, "message": reason})
        elif status == "degraded":
            alerts.append({
                "severity": "warning",
                "model": model,
                "message": f"Health score {score}/100 (avg retries {avg_retries:.2f})",
            })

        models_out.append({
            "model": model,
            "total_runs": total,
            "success_count": ok_count,
            "success_rate": round(success_rate * 100.0, 1),
            "lint_pass_rate": lint_pass_rate,
            "avg_retries": round(avg_retries, 2),
            "p50_latency_ms": p50,
            "p95_latency_ms": p95,
            "rated_up": up,
            "rated_down": down,
            "upvote_pct": round(upvote_ratio * 100.0, 1) if upvote_ratio is not None else None,
            "health_score": score,
            "status": status,
        })

    # Daily trend rows (flat objects friendly to Recharts LineChart/BarChart).
    model_names = [m["model"] for m in models_out]
    trends: List[dict] = []
    for day in sorted(by_day_model.keys()):
        row: Dict[str, Any] = {"date": day, "total_runs": 0}
        day_lats: List[float] = []
        day_ok = 0
        for model, ddocs in by_day_model[day].items():
            cnt = len(ddocs)
            ok = sum(1 for d in ddocs if _is_success(d))
            row["total_runs"] += cnt
            day_ok += ok
            row[f"{model}__rate"] = round((ok / cnt) * 100.0, 1) if cnt else 0.0
            row[f"{model}__count"] = cnt
            for d in ddocs:
                lv = _latency_ms(d)
                if lv is not None:
                    day_lats.append(lv)
        row["overall_success_rate"] = round((day_ok / row["total_runs"]) * 100.0, 1) if row["total_runs"] else 0.0
        row["avg_latency_ms"] = round(sum(day_lats) / len(day_lats), 1) if day_lats else None
        trends.append(row)

    modules_out: List[dict] = []
    for mod, mdocs in sorted(by_module.items(), key=lambda kv: -len(kv[1])):
        cnt = len(mdocs)
        ok = sum(1 for d in mdocs if _is_success(d))
        modules_out.append({
            "module": mod,
            "total_runs": cnt,
            "success_rate": round((ok / cnt) * 100.0, 1) if cnt else 0.0,
        })

    return {
        "window_days": days,
        "generated_at": ref_now.isoformat(),
        "total_runs": kept,
        "models": models_out,
        "model_names": model_names,
        "trends": trends,
        "modules": modules_out,
        "status_counts": dict(status_counts),
        "alerts": alerts,
    }


def create_monitor_router(
    *,
    get_db: Callable[[], Any],
    get_current_user: Callable[..., Any],
) -> APIRouter:
    router = APIRouter()

    @router.get("/admin/llm-metrics")
    async def admin_llm_metrics(
        days: int = Query(14, ge=1, le=90),
        user=Depends(get_current_user),
    ):
        """Admin-only visual LLM health, latency, pass-rate, and alert metrics."""
        if user.get("role") != "admin":
            raise HTTPException(403, "Admin access required")
        db = get_db()
        projection = {
            "_id": 0,
            "model": 1,
            "model_name": 1,
            "module": 1,
            "status": 1,
            "created_at": 1,
            "timestamp": 1,
            "latency_ms": 1,
            "duration_ms": 1,
            "elapsed_ms": 1,
            "duration_s": 1,
            "elapsed_s": 1,
            "retries": 1,
            "repair_attempts": 1,
            "rating": 1,
            "feedback_rating": 1,
            "lint_ok": 1,
            "gates": 1,
            "rtl_gates": 1,
        }
        docs = await db.generations.find({}, projection).sort("created_at", -1).to_list(2000)
        return compute_llm_metrics(docs, days=days)

    return router
