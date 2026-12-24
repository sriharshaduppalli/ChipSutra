"""Promote a human-approved unproven bench to a reusable golden.

An engineer thumbs-up + (optional) corrected SV is not enough: the bench must
kill one mutant of the real RTL before it joins Band A. That is the only way
an unknown DUT class grows the library without inventing a scoreboard.

Promoted rows live in `storage/learning/promoted_goldens.jsonl`. The next
Generate for the same port signature skips the model and emits the saved TB
(module name rewritten). Built-in detectors in `tb_dut_goldens.py` still win.
"""
from __future__ import annotations

import contextvars
import json
import os
import re
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from core.layout import shown_path
from learning_loop import _now, iter_jsonl, learning_dir
from rtl_ports import extract_modules
from tb_skeleton import module_has_known_golden

ALLOWED_SOURCES = ("human_promote", "auto_agent_run", "admin_update", "failfix_upgrade")


# Promoted benches embed a customer's testbench. They must only ever be replayed to the
# tenant (org, else user) that promoted them; a global pool would hand one customer's
# bench to anyone whose design happens to share a port list, and would let anyone poison
# the library. The request handler sets the tenant; no tenant means no promoted bench.
_TENANT: contextvars.ContextVar = contextvars.ContextVar("promote_tenant", default="")


def set_tenant(tenant: Optional[str]) -> None:
    _TENANT.set((tenant or "").strip())


def current_tenant() -> str:
    return _TENANT.get()


def _public_mode() -> bool:
    return os.environ.get("CHIPSUTRA_PUBLIC_MODE", "false").strip().lower() in ("1", "true", "yes")


def _row_visible(row: Dict[str, Any], tenant: str) -> bool:
    owner = str(row.get("tenant") or "")
    if owner:
        return bool(tenant) and owner == tenant
    # Legacy rows from before tenancy have no owner: single-user lab installs only.
    return not _public_mode()


def promoted_path() -> Path:
    return learning_dir() / "promoted_goldens.jsonl"


def port_signature(module: dict) -> List[str]:
    sig = []
    for p in module.get("ports") or []:
        d = (p.get("direction") or "?")[:1]
        sig.append(f"{d}:{(p.get('name') or '').lower()}:{p.get('bits') or 1}")
    return sorted(sig)


def _names(module: dict) -> set:
    return {(p.get("name") or "").lower() for p in (module.get("ports") or [])}


def _new_golden_id() -> str:
    return f"gld_{uuid.uuid4().hex[:12]}"


def _append_row(row: Dict[str, Any]) -> Path:
    path = promoted_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=True) + "\n")
    return path


def _load_state() -> tuple[List[Dict[str, Any]], Set[str], Set[str]]:
    """Return (golden_rows, revoked_ids, superseded_ids) from the append-only log."""
    rows: List[Dict[str, Any]] = []
    revoked: Set[str] = set()
    superseded: Set[str] = set()
    for row in iter_jsonl(promoted_path()):
        kind = row.get("kind") or "promoted_golden"
        if kind == "golden_revocation":
            gid = str(row.get("golden_id") or "")
            if gid:
                revoked.add(gid)
            continue
        if kind == "promoted_golden":
            rows.append(row)
            sid = str(row.get("supersedes_id") or "")
            if sid:
                superseded.add(sid)
    return rows, revoked, superseded


def _latest_for_sig(tenant: str, want_sig: List[str]) -> Optional[Dict[str, Any]]:
    rows, revoked, superseded = _load_state()
    best = None
    for row in rows:
        gid = str(row.get("id") or "")
        if gid and (gid in revoked or gid in superseded):
            continue
        if str(row.get("tenant") or "") != tenant:
            continue
        if list(row.get("port_sig") or []) == want_sig:
            best = row
    return best


def find_promoted(module: dict) -> Optional[Dict[str, Any]]:
    if not module or not module.get("ports"):
        return None
    if module_has_known_golden(module):
        return None
    want = port_signature(module)
    want_names = _names(module)
    rows, revoked, superseded = _load_state()
    best = None
    tenant = current_tenant()
    for row in rows:
        gid = str(row.get("id") or "")
        if gid and (gid in revoked or gid in superseded):
            continue
        if not row.get("mutant_killed"):
            continue
        if not _row_visible(row, tenant):
            continue
        if list(row.get("port_sig") or []) == want:
            best = row
        elif best is None:
            saved_names = {str(n).lower() for n in (row.get("port_names") or [])}
            if saved_names and saved_names == want_names:
                best = row
    return best


def list_promoted_goldens(
    *,
    tenant: Optional[str] = None,
    all_tenants: bool = False,
    include_inactive: bool = False,
) -> List[Dict[str, Any]]:
    """Return metadata for promoted goldens (never dumps full TB body)."""
    rows, revoked, superseded = _load_state()
    eff_tenant = (tenant if tenant is not None else current_tenant()).strip()
    out: List[Dict[str, Any]] = []
    for row in rows:
        if not all_tenants and not _row_visible(row, eff_tenant):
            continue
        gid = str(row.get("id") or "")
        is_revoked = bool(gid and gid in revoked)
        is_superseded = bool(gid and gid in superseded)
        if not include_inactive and (is_revoked or is_superseded):
            continue
        out.append({
            "id": gid,
            "tenant": row.get("tenant") or "",
            "dut": row.get("dut") or "",
            "protocol": row.get("protocol") or "generic",
            "port_sig": row.get("port_sig") or [],
            "source": row.get("source") or "human_promote",
            "promoted_by": row.get("promoted_by") or "",
            "version": int(row.get("version") or 1),
            "supersedes_id": row.get("supersedes_id") or None,
            "mutant_killed": bool(row.get("mutant_killed")),
            "mutant": row.get("mutant") or "",
            "kill_rate": row.get("kill_rate"),
            "killed": row.get("killed"),
            "total": row.get("total"),
            "revoked": is_revoked,
            "superseded": is_superseded,
            "created_at": row.get("created_at") or "",
            "note": row.get("note") or "",
        })
    return list(reversed(out))


def admin_revoke_golden(
    golden_id: str,
    *,
    revoked_by: str = "",
    reason: str = "",
) -> Dict[str, Any]:
    """Append an auditable revocation record so a promoted golden rolls back immediately."""
    gid = (golden_id or "").strip()
    if not gid:
        return {"ok": False, "reason": "missing_golden_id"}
    rows, revoked, _superseded = _load_state()
    target = next((r for r in rows if str(r.get("id") or "") == gid), None)
    if target is None:
        return {"ok": False, "reason": "not_found"}
    if gid in revoked:
        return {"ok": False, "reason": "already_revoked", "golden_id": gid}
    rec = {
        "kind": "golden_revocation",
        "golden_id": gid,
        "revoked_by": (revoked_by or "").strip(),
        "reason": (reason or "")[:300],
        "revoked_at": _now(),
    }
    path = _append_row(rec)
    return {
        "ok": True,
        "reason": "revoked",
        "golden_id": gid,
        "dut": target.get("dut") or "",
        "path": shown_path(path),
    }


def auto_promote_verified(
    *,
    rtl: str,
    tb_sv: str,
    verdict: str,
    mutation: Optional[Dict[str, Any]],
    dut_name: str = "",
    protocol: str = "",
    tenant: str = "",
    promoted_by: str = "",
    min_mutants: int = 2,
    note: str = "",
) -> Dict[str, Any]:
    """Fast-path tenant auto-promotion from an already-verified agent run.

    Reuses the real Verilator + mutation proof from `run_agentic_pipeline(...)`
    with zero extra simulation cost. Refuses anything below `verified_oss` +
    100% mutant kill rate (`kill_rate == 1.0`) + `total >= min_mutants`.
    """
    if verdict != "verified_oss":
        return {"ok": False, "reason": "verdict_not_verified_oss", "verdict": verdict}
    mut = mutation or {}
    total = int(mut.get("total") or 0)
    killed = int(mut.get("killed") or 0)
    kill_rate = float(mut.get("kill_rate") or 0.0)
    if total < max(1, min_mutants) or killed < total or kill_rate < 1.0:
        return {
            "ok": False,
            "reason": "insufficient_mutant_kill",
            "killed": killed,
            "total": total,
            "kill_rate": kill_rate,
        }
    eff_tenant = (tenant or current_tenant() or "").strip()
    if _public_mode() and not eff_tenant:
        return {"ok": False, "reason": "missing_tenant"}
    mods = extract_modules(rtl or "")
    with_ports = [m for m in mods if m.get("ports")]
    if not with_ports:
        return {"ok": False, "reason": "no_port_list"}
    if module_has_known_golden(with_ports[0]):
        return {"ok": False, "reason": "already_golden"}
    tb = (tb_sv or "").strip()
    if not tb:
        return {"ok": False, "reason": "empty_tb"}

    dut = dut_name or with_ports[0].get("name") or "dut"
    sig = port_signature(with_ports[0])
    prev = _latest_for_sig(eff_tenant, sig)
    prev_id = str(prev.get("id") or "") if prev else ""
    version = (int(prev.get("version") or 1) + 1) if prev else 1
    first_killed = next(
        (m.get("mutant") for m in (mut.get("mutants") or []) if m.get("status") == "killed"),
        "verified_oss_suite",
    )
    gid = _new_golden_id()
    row = {
        "id": gid,
        "kind": "promoted_golden",
        "source": "auto_agent_run",
        "promoted_by": (promoted_by or "").strip(),
        "tenant": eff_tenant,
        "version": version,
        "supersedes_id": prev_id or None,
        "generation_id": "",
        "created_at": _now(),
        "dut": dut,
        "protocol": protocol or "generic",
        "port_sig": sig,
        "port_names": [p.get("name") for p in with_ports[0].get("ports") or []],
        "mutant_killed": True,
        "mutant": str(first_killed),
        "kill_rate": kill_rate,
        "killed": killed,
        "total": total,
        "tried": total,
        "note": (note or f"Auto-promoted from verified_oss ({killed}/{total} mutants killed)")[:300],
        "tb_sv": tb[:200_000],
    }
    path = _append_row(row)
    return {
        "ok": True,
        "reason": "auto_promoted",
        "id": gid,
        "version": version,
        "supersedes_id": prev_id or None,
        "dut": dut,
        "source": "auto_agent_run",
        "kill_rate": kill_rate,
        "killed": killed,
        "total": total,
        "port_sig": sig,
        "path": shown_path(path),
    }


def golden_learning_digest(*, min_count: int = 1) -> Dict[str, Any]:
    """Summarize promoted goldens and verified failfix error clusters for global PR review."""
    active = list_promoted_goldens(all_tenants=True, include_inactive=False)
    sig_counts: Counter[str] = Counter()
    for r in active:
        sig_counts[",".join(r.get("port_sig") or [])] += 1

    failfix_counts: Counter[str] = Counter()
    failfix_verified: Counter[str] = Counter()
    try:
        from failfix_log import failfix_path

        for row in iter_jsonl(failfix_path()):
            codes = row.get("error_codes") or []
            if isinstance(codes, str):
                codes = [codes]
            for c in codes:
                key = str(c).strip().upper()
                if not key:
                    continue
                failfix_counts[key] += 1
                if row.get("verified"):
                    failfix_verified[key] += 1
    except Exception:
        pass

    return {
        "active_promoted_count": len(active),
        "by_source": dict(Counter(r["source"] for r in active)),
        "top_port_signatures": [
            {"port_sig": k, "count": v}
            for k, v in sig_counts.most_common(10)
            if v >= min_count
        ],
        "failfix_clusters": [
            {
                "error_code": code,
                "total": cnt,
                "verified_fixes": failfix_verified[code],
            }
            for code, cnt in failfix_counts.most_common(10)
            if cnt >= min_count
        ],
    }


def apply_promoted(module: dict, row: Dict[str, Any]) -> str:
    sv = row.get("tb_sv") or ""
    old = row.get("dut") or "dut"
    new = module.get("name") or old
    if old and new and old != new:
        sv = re.sub(rf"\b{re.escape(old)}\b", new, sv)
    return sv


def try_render_promoted(module: dict) -> Optional[str]:
    row = find_promoted(module)
    if not row:
        return None
    sv = apply_promoted(module, row)
    return sv or None


def try_promote(
    *,
    rtl: str,
    tb_sv: str,
    generation_id: str = "",
    dut_name: str = "",
    protocol: str = "",
    note: str = "",
    tenant: str = "",
    source: str = "human_promote",
    promoted_by: str = "",
    supersedes_id: str = "",
) -> Dict[str, Any]:
    """Sim the bench, kill one mutant, then persist. Never invents a model."""
    from dv_mutation import first_killing_mutant
    from dv_verify import verify_testbench

    if source not in ALLOWED_SOURCES:
        source = "human_promote"
    mods = extract_modules(rtl or "")
    with_ports = [m for m in mods if m.get("ports")]
    if not with_ports:
        return {"ok": False, "reason": "no_port_list"}
    if source != "admin_update" and module_has_known_golden(with_ports[0]):
        return {
            "ok": False,
            "reason": "already_golden",
            "note": "A built-in detector already covers this port set.",
        }
    tb = (tb_sv or "").strip()
    if not tb:
        return {"ok": False, "reason": "empty_tb"}
    dut = dut_name or with_ports[0].get("name") or "dut"
    rtl_name = f"{dut}.sv"
    tb_name = f"{dut}_tb.sv"
    base = verify_testbench([(rtl_name, rtl)], tb, tb_name=tb_name, mode="run", timeout_s=90.0)
    if not base.get("ok"):
        return {
            "ok": False,
            "reason": "sim_failed",
            "verify": {"reason": base.get("reason"), "errors": (base.get("errors") or [])[:4]},
        }
    kill = first_killing_mutant(rtl, tb, rtl_name, tb_name)
    killed, tried = kill["mutant"], kill["tried"]
    if not killed:
        return {
            "ok": False,
            "reason": "mutant_survived",
            "tried": tried,
            "note": "The bench PASSed the real RTL but did not fail any mutant — it is not a golden.",
        }
    eff_tenant = (tenant or current_tenant() or "").strip()
    sig = port_signature(with_ports[0])
    prev = _latest_for_sig(eff_tenant, sig)
    prev_id = (supersedes_id or (str(prev.get("id") or "") if prev else "")).strip()
    version = (int(prev.get("version") or 1) + 1) if prev else 1
    gid = _new_golden_id()
    row = {
        "id": gid,
        "kind": "promoted_golden",
        "source": source,
        "promoted_by": (promoted_by or "").strip(),
        "tenant": eff_tenant,
        "version": version,
        "supersedes_id": prev_id or None,
        "generation_id": generation_id,
        "created_at": _now(),
        "dut": dut,
        "protocol": protocol or "generic",
        "port_sig": sig,
        "port_names": [p.get("name") for p in with_ports[0].get("ports") or []],
        "mutant_killed": True,
        "mutant": killed,
        "tried": tried,
        "note": (note or "")[:300],
        "tb_sv": tb[:200_000],
    }
    path = _append_row(row)
    return {
        "ok": True,
        "reason": "promoted",
        "id": gid,
        "version": version,
        "supersedes_id": prev_id or None,
        "source": source,
        "dut": dut,
        "mutant": killed,
        "port_sig": row["port_sig"],
        "path": shown_path(path),
    }
