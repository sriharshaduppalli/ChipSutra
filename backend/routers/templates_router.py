"""Templates gallery router (verified starter packs + chiplet prompt seeds)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

_MAS_EXAMPLES_DIR = Path(__file__).resolve().parent.parent.parent / "docs" / "mas_examples"

CHIPLET_TEMPLATES: List[dict] = [
    # --- Verified starter packs (backed by golden DUTs & MAS specs) ---
    {
        "id": "golden-counter",
        "name": "4-bit Synchronous Counter",
        "category": "Verified IP",
        "tier": "verified",
        "design_type": "block",
        "description": "Known-good synchronous counter RTL with self-checking class-based SV testbench. Passes Verilator lint and simulation out of the box.",
        "tags": ["Counter", "RTL", "Self-Checking TB", "Golden"],
        "modules": ["testbench", "assertions", "covergroups"],
        "prompt_seed": "Generate SVA assertions and functional covergroups for a 4-bit synchronous counter with active-low reset, enable, wrap-around, and terminal count.",
        "starter_files": [
            {"source": "golden", "name": "counter.sv", "kind": "rtl"},
            {"source": "golden", "name": "counter_class_sv_tb.sv", "kind": "tb"},
        ],
    },
    {
        "id": "golden-sync-fifo",
        "name": "Synchronous FIFO",
        "category": "Verified IP",
        "tier": "verified",
        "design_type": "block",
        "description": "Verified synchronous FIFO with full/empty flags, self-checking TB, and class-based SystemVerilog reference environment.",
        "tags": ["FIFO", "Memory", "Self-Checking TB", "Golden"],
        "modules": ["testbench", "assertions", "covergroups"],
        "prompt_seed": "Generate protocol assertions and coverage for a synchronous FIFO covering full/empty boundary writes and reads, simultaneous push/pop, and reset recovery.",
        "starter_files": [
            {"source": "golden", "name": "fifo.sv", "kind": "rtl"},
            {"source": "golden", "name": "fifo_tb.sv", "kind": "tb"},
            {"source": "golden", "name": "sync_fifo_class_sv_tb.sv", "kind": "tb"},
        ],
    },
    {
        "id": "golden-mux-4to1",
        "name": "4:1 Combinational Mux",
        "category": "Verified IP",
        "tier": "verified",
        "design_type": "block",
        "description": "Combinational 4:1 multiplexer reference RTL (no clock invented) with verified class-based SystemVerilog testbench.",
        "tags": ["Combinational", "Mux", "Golden"],
        "modules": ["testbench", "assertions"],
        "prompt_seed": "Generate exhaustive verification assertions and coverpoints for a 4:1 combinational multiplexer covering all select values and data bit toggles.",
        "starter_files": [
            {"source": "golden", "name": "mux_4to1.sv", "kind": "rtl"},
            {"source": "golden", "name": "mux_4to1_class_sv_tb.sv", "kind": "tb"},
        ],
    },
    {
        "id": "golden-axi-lite-slave",
        "name": "AXI4-Lite Register Slave",
        "category": "Verified IP",
        "tier": "verified",
        "design_type": "block",
        "description": "Verified AXI4-Lite register slave RTL paired with smoke and class-based SystemVerilog testbenches.",
        "tags": ["AXI4-Lite", "AMBA", "Bus IP", "Golden"],
        "modules": ["testbench", "assertions", "covergroups"],
        "prompt_seed": "Generate AXI4-Lite protocol assertions and covergroups covering AW/W/B and AR/R handshakes, backpressure stalls, and invalid address SLVERR responses.",
        "starter_files": [
            {"source": "golden", "name": "axi_lite_slave.sv", "kind": "rtl"},
            {"source": "golden", "name": "axi_lite_slave_tb.sv", "kind": "tb"},
            {"source": "golden", "name": "axi_lite_class_sv_tb.sv", "kind": "tb"},
        ],
    },
    {
        "id": "mas-axis-skid-buf",
        "name": "AXI-Stream Skid Buffer (32-bit)",
        "category": "Verified IP",
        "tier": "verified",
        "design_type": "block",
        "description": "Full micro-architecture spec (ports, timing, invariants, corner cases) for a 32-bit AXI-Stream skid buffer ready for Spec → RTL.",
        "tags": ["AXI-Stream", "Skid Buffer", "MAS Spec"],
        "modules": ["spec2rtl", "assertions", "testbench"],
        "prompt_seed": "Synthesize a Verilator-clean 32-bit AXI-Stream skid buffer with zero-bubble throughput, full backpressure handling, and ready/valid stability assertions.",
        "starter_files": [
            {"source": "mas", "name": "01_block_axis_skid_buf_32.md", "kind": "spec"},
        ],
    },
    {
        "id": "mas-apb-spi-master",
        "name": "APB SPI Master (8-bit)",
        "category": "Verified IP",
        "tier": "verified",
        "design_type": "block",
        "description": "IP-level MAS spec with CSR register map, FSM table, APB interface, and SPI Mode 0 timing rules ready for Spec → RTL.",
        "tags": ["APB", "SPI", "CSR", "FSM", "MAS Spec"],
        "modules": ["spec2rtl", "testbench", "assertions"],
        "prompt_seed": "Generate an APB-controlled 8-bit SPI master with CSR register bank, explicit-width FSM, chip-select control, and protocol assertions.",
        "starter_files": [
            {"source": "mas", "name": "02_ip_apb_spi_master_8.md", "kind": "spec"},
        ],
    },
    {
        "id": "mas-dma-periph-subsys",
        "name": "Dual-Clock Stream DMA Subsystem",
        "category": "Subsystem",
        "tier": "verified",
        "design_type": "subsystem",
        "description": "Subsystem MAS spec with pclk/dclk CDC rules (cdc_sync_2ff, cdc_pulse_toggle, fifo_async_gray), register map, and invariants.",
        "tags": ["DMA", "CDC", "Dual-Clock", "Subsystem", "MAS Spec"],
        "modules": ["spec2rtl", "cdc", "assertions"],
        "prompt_seed": "Generate a dual-clock stream DMA subsystem with strict CDC crossings (2-FF sync, pulse toggle, async Gray FIFO) and formal CDC invariants.",
        "starter_files": [
            {"source": "mas", "name": "03_subsystem_dma_periph_subsys.md", "kind": "spec"},
        ],
    },
    {
        "id": "mas-mini-periph-soc",
        "name": "Mini Peripheral SoC Top",
        "category": "SoC",
        "tier": "verified",
        "design_type": "soc",
        "description": "SoC-level MAS spec with address decode, reset synchronization, IRQ aggregation, and verification exit criteria.",
        "tags": ["SoC", "Address Decode", "Reset Sync", "MAS Spec"],
        "modules": ["spec2rtl", "testplan", "assertions"],
        "prompt_seed": "Generate the mini peripheral SoC top integration with address decoder, reset synchronizer, interrupt controller, and verification plan.",
        "starter_files": [
            {"source": "mas", "name": "04_soc_mini_periph_soc_top.md", "kind": "spec"},
        ],
    },
    # --- Prompt-only chiplet / interconnect starter seeds ---
    {
        "id": "ucie-basic",
        "name": "UCIe Basic Interconnect",
        "category": "UCIe",
        "tier": "prompt_only",
        "description": "Universal Chiplet Interconnect Express — physical + link layer verification skeleton with lane-repair, sideband, and mainband checkers.",
        "tags": ["UCIe", "Chiplet", "Interconnect", "Physical Layer"],
        "modules": ["testbench", "assertions", "covergroups"],
        "prompt_seed": "Generate a UCIe 1.0 verification testbench for the mainband and sideband channels. Cover: lane repair, sideband init sequence, retimer/redriver modes, error injection on FLIT boundaries, and CRC checks. Include SVA for protocol correctness.",
    },
    {
        "id": "ucie-flit",
        "name": "UCIe FLIT Layer",
        "category": "UCIe",
        "tier": "prompt_only",
        "description": "FLIT-level protocol verification: 64B/256B FLIT formatting, CRC, retry buffers, and credit-based flow control.",
        "tags": ["UCIe", "FLIT", "Flow Control"],
        "modules": ["testbench", "assertions", "coverage_holes"],
        "prompt_seed": "Generate verification for UCIe FLIT layer including 64B and 256B FLIT modes, CRC validation, retry buffer overflow tests, and credit-based flow control assertions.",
    },
    {
        "id": "bow-basic",
        "name": "BoW Interconnect",
        "category": "BoW",
        "tier": "prompt_only",
        "description": "Bunch-of-Wires die-to-die interconnect: single-ended parallel bus with source-synchronous clocking. Includes eye monitor and skew checks.",
        "tags": ["BoW", "OCP", "Die-to-Die", "SerDes"],
        "modules": ["testbench", "assertions", "covergroups"],
        "prompt_seed": "Generate a BoW (Bunch of Wires) verification environment for a 16-bit slice. Include source-synchronous clock, eye monitor, skew tolerance tests, and per-wire error injection.",
    },
    {
        "id": "chiplet-power",
        "name": "Chiplet Power Domain",
        "category": "Chiplet",
        "tier": "prompt_only",
        "description": "Multi-chiplet power sequencing, isolation cells and level shifters verification.",
        "tags": ["Power", "UPF", "Isolation", "Multi-Chiplet"],
        "modules": ["testbench", "assertions", "checkers"],
        "prompt_seed": "Generate assertions and checkers for chiplet power sequencing: verify isolation cell activation ordering, level shifter enable, and retention sequencing across sleep/wake transitions.",
    },
    {
        "id": "chiplet-security",
        "name": "Chiplet Root-of-Trust",
        "category": "Chiplet",
        "tier": "prompt_only",
        "description": "Cross-chiplet root-of-trust attestation and secure boot verification patterns.",
        "tags": ["Security", "Root-of-Trust", "Secure Boot"],
        "modules": ["testbench", "assertions", "checkers"],
        "prompt_seed": "Generate a verification environment for cross-chiplet root-of-trust attestation: challenge-response flow, secure boot chain-of-trust, and side-channel resistance checks.",
    },
    {
        "id": "axi4-ip",
        "name": "AXI4 IP Block",
        "category": "IP",
        "tier": "prompt_only",
        "description": "AMBA AXI4 master/slave IP verification with burst types, out-of-order responses, and QoS.",
        "tags": ["AXI4", "AMBA", "IP"],
        "modules": ["testbench", "assertions", "covergroups"],
        "prompt_seed": "Generate a UVM testbench for an AXI4 slave with support for INCR/WRAP bursts, out-of-order response IDs, and QoS-based arbitration. Include cover groups for burst types × QoS × response codes.",
    },
]


class InstantiateTemplateIn(BaseModel):
    name: Optional[str] = None
    workspace_id: Optional[str] = None


def public_template(t: dict) -> dict:
    files = t.get("starter_files") or []
    out = {k: v for k, v in t.items() if k != "starter_files"}
    out["tier"] = t.get("tier", "prompt_only")
    out["starter_count"] = len(files)
    out["has_starter"] = bool(files)
    out["starter_filenames"] = [f["name"] for f in files]
    return out


def resolve_template_file(entry: dict, golden_dir: Path, mas_dir: Path = _MAS_EXAMPLES_DIR) -> Optional[Path]:
    src = entry.get("source")
    name = entry.get("name", "")
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    base = golden_dir if src == "golden" else (mas_dir if src == "mas" else None)
    if base is None:
        return None
    path = (base / name).resolve()
    try:
        path.relative_to(base.resolve())
    except ValueError:
        return None
    return path if path.is_file() else None


def create_templates_router(
    *,
    get_db: Callable[[], Any],
    get_current_user: Callable[..., Any],
    get_workspace_role: Callable[[str, str], Awaitable[Optional[str]]],
    upsert_project_text_file: Callable[..., Awaitable[dict]],
    golden_dir: Path,
) -> APIRouter:
    router = APIRouter()

    @router.get("/templates")
    async def list_templates():
        return [public_template(t) for t in CHIPLET_TEMPLATES]

    @router.get("/templates/{tid}")
    async def get_template(tid: str):
        for t in CHIPLET_TEMPLATES:
            if t["id"] == tid:
                return public_template(t)
        raise HTTPException(404, "Template not found")

    @router.post("/templates/{tid}/instantiate")
    async def instantiate_template(
        tid: str,
        inp: Optional[InstantiateTemplateIn] = None,
        user=Depends(get_current_user),
    ):
        """Create a new project preloaded with a verified template's starter files."""
        tpl = next((t for t in CHIPLET_TEMPLATES if t["id"] == tid), None)
        if not tpl:
            raise HTTPException(404, "Template not found")
        starter_files = tpl.get("starter_files") or []
        if not starter_files:
            raise HTTPException(400, "This template is prompt-only and has no starter files to instantiate")

        body = inp or InstantiateTemplateIn()
        if body.workspace_id:
            role = await get_workspace_role(body.workspace_id, user["id"])
            if not role:
                raise HTTPException(403, "You are not a member of that workspace")

        db = get_db()
        pid = str(uuid.uuid4())
        proj_name = (body.name or "").strip() or tpl["name"]
        doc = {
            "id": pid,
            "user_id": user["id"],
            "workspace_id": body.workspace_id,
            "org_id": None,
            "name": proj_name,
            "description": tpl["description"],
            "design_type": tpl.get("design_type", "block"),
            "language": "systemverilog",
            "collaborators": [],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.projects.insert_one(doc)
        doc.pop("_id", None)

        imported: List[dict] = []
        for entry in starter_files:
            p = resolve_template_file(entry, golden_dir)
            if not p:
                continue
            content = p.read_text(encoding="utf-8", errors="ignore")
            rec = await upsert_project_text_file(
                project_id=pid,
                filename=p.name,
                content=content,
                kind=entry.get("kind", "spec"),
                content_type="text/plain; charset=utf-8",
            )
            imported.append(rec)

        return {"project": doc, "files": imported, "template": public_template(tpl)}

    return router
