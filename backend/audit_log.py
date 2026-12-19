"""Tamper-evident hash-chained security audit log.

Every security-sensitive action (login, password reset, API key lifecycle, org
membership/plan mutations, sign-off waivers & human signatures) appends an
immutable entry chained via SHA-256 (`prev_hash` -> `entry_hash`) per tenant.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any, Dict, List, Optional, Sequence

from core.timeutil import now_iso

GENESIS_HASH = "GENESIS"


def _canonical(doc: Dict[str, Any]) -> str:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_entry_hash(prev_hash: str, body: Dict[str, Any]) -> str:
    material = f"{prev_hash or GENESIS_HASH}:{_canonical(body)}"
    return hashlib.sha256(material.encode("utf-8", "replace")).hexdigest()


def build_audit_entry(
    *,
    seq: int,
    prev_hash: str,
    action: str,
    actor_id: str,
    actor_email: str = "",
    org_id: Optional[str] = None,
    project_id: Optional[str] = None,
    target_type: str = "",
    target_id: str = "",
    ip: str = "",
    meta: Optional[Dict[str, Any]] = None,
    created_at: Optional[str] = None,
) -> Dict[str, Any]:
    """Build one deterministic hash-chained audit entry."""
    body: Dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "seq": int(seq),
        "chain_scope": f"org:{org_id}" if org_id else f"user:{actor_id or 'anon'}",
        "org_id": org_id or None,
        "project_id": project_id or None,
        "action": (action or "").strip(),
        "actor_id": (actor_id or "").strip(),
        "actor_email": (actor_email or "").strip().lower(),
        "target_type": (target_type or "").strip(),
        "target_id": (target_id or "").strip(),
        "ip": (ip or "").strip(),
        "meta": dict(meta or {}),
        "created_at": created_at or now_iso(),
    }
    prev = (prev_hash or GENESIS_HASH).strip()
    entry_hash = compute_entry_hash(prev, body)
    return {**body, "prev_hash": prev, "entry_hash": entry_hash}


def verify_audit_chain(entries: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Verify hash continuity (`prev_hash` -> `entry_hash`) across ordered entries."""
    ordered = sorted(entries or [], key=lambda e: int(e.get("seq") or 0))
    expected_prev = GENESIS_HASH
    checked = 0
    for idx, entry in enumerate(ordered):
        checked += 1
        prev = str(entry.get("prev_hash") or "")
        if idx > 0 and prev != expected_prev:
            return {
                "ok": False,
                "checked": checked,
                "broken_at_seq": entry.get("seq"),
                "reason": f"prev_hash mismatch at seq {entry.get('seq')}",
            }
        if idx == 0 and int(entry.get("seq") or 1) == 1 and prev != GENESIS_HASH:
            return {
                "ok": False,
                "checked": checked,
                "broken_at_seq": entry.get("seq"),
                "reason": "seq 1 must anchor to GENESIS",
            }
        body = {k: v for k, v in entry.items() if k not in ("prev_hash", "entry_hash", "_id")}
        recomputed = compute_entry_hash(prev, body)
        if recomputed != entry.get("entry_hash"):
            return {
                "ok": False,
                "checked": checked,
                "broken_at_seq": entry.get("seq"),
                "reason": f"entry_hash tampered at seq {entry.get('seq')}",
            }
        expected_prev = str(entry.get("entry_hash") or "")
    return {"ok": True, "checked": checked, "head_hash": expected_prev if checked else None}


async def record_audit_event(
    db,
    *,
    action: str,
    actor_id: str,
    actor_email: str = "",
    org_id: Optional[str] = None,
    project_id: Optional[str] = None,
    target_type: str = "",
    target_id: str = "",
    ip: str = "",
    meta: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Append a hash-chained audit event into `db.audit_logs`. Never raises into caller."""
    try:
        scope = f"org:{org_id}" if org_id else f"user:{actor_id or 'anon'}"
        prev_doc = await db.audit_logs.find_one(
            {"chain_scope": scope},
            {"_id": 0, "seq": 1, "entry_hash": 1},
            sort=[("seq", -1)],
        )
        seq = int((prev_doc or {}).get("seq") or 0) + 1
        prev_hash = str((prev_doc or {}).get("entry_hash") or GENESIS_HASH)
        entry = build_audit_entry(
            seq=seq,
            prev_hash=prev_hash,
            action=action,
            actor_id=actor_id,
            actor_email=actor_email,
            org_id=org_id,
            project_id=project_id,
            target_type=target_type,
            target_id=target_id,
            ip=ip,
            meta=meta,
        )
        await db.audit_logs.insert_one(dict(entry))
        return entry
    except Exception:
        return None
