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
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from learning_loop import _now, iter_jsonl, learning_dir
from rtl_ports import extract_modules
from tb_skeleton import module_has_known_golden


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


def find_promoted(module: dict) -> Optional[Dict[str, Any]]:
    if not module or not module.get("ports"):
        return None
    if module_has_known_golden(module):
        return None
    want = port_signature(module)
    want_names = _names(module)
    best = None
    tenant = current_tenant()
    for row in iter_jsonl(promoted_path()):
        if not row.get("mutant_killed"):
            continue
        if not _row_visible(row, tenant):
            continue
        if list(row.get("port_sig") or []) == want:
            best = row
            break
        saved_names = {str(n).lower() for n in (row.get("port_names") or [])}
        if saved_names and saved_names == want_names:
            best = row
    return best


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
) -> Dict[str, Any]:
    """Sim the bench, kill one mutant, then persist. Never invents a model."""
    from dv_mutation import generate_mutants
    from dv_verify import verify_testbench

    mods = extract_modules(rtl or "")
    with_ports = [m for m in mods if m.get("ports")]
    if not with_ports:
        return {"ok": False, "reason": "no_port_list"}
    if module_has_known_golden(with_ports[0]):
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
    killed = None
    tried = []
    for name, mutated in generate_mutants(rtl):
        tried.append(name)
        r = verify_testbench([(rtl_name, mutated)], tb, tb_name=tb_name, mode="run", timeout_s=90.0)
        if r.get("reason") == "verilator_failed" and r.get("sim_pass") is None:
            continue
        if not r.get("ok"):
            killed = name
            break
    if not killed:
        return {
            "ok": False,
            "reason": "mutant_survived",
            "tried": tried,
            "note": "The bench PASSed the real RTL but did not fail any mutant — it is not a golden.",
        }
    row = {
        "kind": "promoted_golden",
        "tenant": (tenant or current_tenant() or "").strip(),
        "generation_id": generation_id,
        "created_at": _now(),
        "dut": dut,
        "protocol": protocol or "generic",
        "port_sig": port_signature(with_ports[0]),
        "port_names": [p.get("name") for p in with_ports[0].get("ports") or []],
        "mutant_killed": True,
        "mutant": killed,
        "tried": tried,
        "note": (note or "")[:300],
        "tb_sv": tb[:200_000],
    }
    path = promoted_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        import json

        f.write(json.dumps(row, ensure_ascii=True) + "\n")
    return {
        "ok": True,
        "reason": "promoted",
        "dut": dut,
        "mutant": killed,
        "port_sig": row["port_sig"],
        "path": str(path),
    }
