"""Hierarchical design-level Knowledge Graph loader & validator.

Keeps language/methodology curriculum (`sv_uvm_knowledge_graph.json`) strictly
separate from design-hierarchy KGs:
  - block
  - ip
  - subsystem
  - soc
  - chiplet
  - interchiplet
Plus the cross-cutting `cross_cutting` overlay (`kg_clock_reset_power.json`).
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Tuple

from core.layout import KNOWLEDGE_DIR

KG_DIR = KNOWLEDGE_DIR / "kg"

DESIGN_KG_FILES: Dict[str, str] = {
    "block": "kg_block.json",
    "ip": "kg_ip.json",
    "subsystem": "kg_subsystem.json",
    "soc": "kg_soc.json",
    "chiplet": "kg_chiplet.json",
    "interchiplet": "kg_interchiplet.json",
}
CROSS_CUTTING_KG_FILE = "kg_clock_reset_power.json"
CROSS_LEVEL_KG_FILE = "kg_cross_level.json"
LANGUAGE_KG_FILE = "sv_uvm_knowledge_graph.json"


@lru_cache(maxsize=16)
def load_kg_file(filename: str) -> Dict[str, Any]:
    path = KG_DIR / filename
    return json.loads(path.read_text(encoding="utf-8"))


def load_level_kg(level: str, *, include_crp: bool = False) -> Dict[str, Any]:
    """Load one design-level KG (and optionally the clock/reset/power overlay)."""
    key = (level or "block").strip().lower()
    if key not in DESIGN_KG_FILES:
        key = "block"
    primary = load_kg_file(DESIGN_KG_FILES[key])
    out: Dict[str, Any] = {
        "level": key,
        "primary": primary,
    }
    if include_crp:
        out["clock_reset_power"] = load_kg_file(CROSS_CUTTING_KG_FILE)
    return out


def validate_kg(kg: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Validate minimal schema invariants: unique node IDs, valid edge endpoints."""
    errors: List[str] = []
    for req_key in ("name", "level", "version", "nodes", "edges"):
        if req_key not in kg:
            errors.append(f"missing top-level key: {req_key}")
    nodes = kg.get("nodes") or []
    edges = kg.get("edges") or []
    seen_ids = set()
    for n in nodes:
        nid = n.get("id")
        if not nid or not isinstance(nid, str):
            errors.append(f"node missing string id: {n!r}")
            continue
        if nid in seen_ids:
            errors.append(f"duplicate node id: {nid}")
        seen_ids.add(nid)
    for e in edges:
        src, dst, rel = e.get("src"), e.get("dst"), e.get("rel")
        if src not in seen_ids:
            errors.append(f"edge src not found: {src!r}")
        if dst not in seen_ids:
            errors.append(f"edge dst not found: {dst!r}")
        if not rel or not isinstance(rel, str):
            errors.append(f"edge missing rel: {e!r}")
    return len(errors) == 0, errors


def load_cross_level_links() -> List[Dict[str, Any]]:
    """Return cross-level dependency links between design KGs and CRP overlay."""
    data = load_kg_file(CROSS_LEVEL_KG_FILE)
    return list(data.get("links") or [])


def validate_cross_level_links(data: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Validate cross-level dependency index entries and optional node refs."""
    errors: List[str] = []
    valid_src_levels = set(DESIGN_KG_FILES) | {"clock_reset_power"}
    valid_dst_levels = valid_src_levels | {"all_functional", "power_gated_ip_subsystem"}
    node_ids_by_level: Dict[str, set] = {}
    for lvl, fname in DESIGN_KG_FILES.items():
        node_ids_by_level[lvl] = {n["id"] for n in (load_kg_file(fname).get("nodes") or [])}
    node_ids_by_level["clock_reset_power"] = {
        n["id"] for n in (load_kg_file(CROSS_CUTTING_KG_FILE).get("nodes") or [])
    }

    for i, link in enumerate(data.get("links") or []):
        sl = link.get("src_level")
        dl = link.get("dst_level")
        if sl not in valid_src_levels:
            errors.append(f"link[{i}] invalid src_level: {sl!r}")
        if dl not in valid_dst_levels:
            errors.append(f"link[{i}] invalid dst_level: {dl!r}")
        if not link.get("dependency"):
            errors.append(f"link[{i}] missing dependency")
        if not link.get("dst_scope"):
            errors.append(f"link[{i}] missing dst_scope")
        sn = link.get("src_node")
        if sn and sl in node_ids_by_level and sn not in node_ids_by_level[sl]:
            errors.append(f"link[{i}] src_node not found in {sl}: {sn!r}")
        dn = link.get("dst_node")
        if dn and dl in node_ids_by_level and dn not in node_ids_by_level[dl]:
            errors.append(f"link[{i}] dst_node not found in {dl}: {dn!r}")
    return len(errors) == 0, errors


def kg_gates_for_level(level: str, *, include_crp: bool = False) -> List[str]:
    """Return deduplicated verification gate names for a design level."""
    bundle = load_level_kg(level, include_crp=include_crp)
    gates: List[str] = []
    seen = set()
    sources = [bundle["primary"]]
    if "clock_reset_power" in bundle:
        sources.append(bundle["clock_reset_power"])
    for kg in sources:
        for n in kg.get("nodes") or []:
            for g in n.get("gates") or []:
                if g not in seen:
                    seen.add(g)
                    gates.append(g)
    return gates
