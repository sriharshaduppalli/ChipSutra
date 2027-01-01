"""Typed intermediate representation (`SpecIR`) for arbitrary hardware specifications.

Design principles (referencing Cirbuild-Spec2RTL, PeakRDL, and mini-spec2rtl-agent):
  - Pydantic v2 schema as the single contract between ingestion, LLM gap-fill,
    graph construction, RTL/SVA generation, and coverage reporting.
  - Deterministic-first pre-pass (`build_spec_ir_deterministic`) populates every
    structured fact with 0 LLM tokens.
  - Every unclaimed/prose section is explicitly recorded in `unmapped_items` so
    nothing is silently dropped before downstream LLM synthesis.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

from pydantic import BaseModel, Field

from spec_ingest import SpecBundle, load_spec_bundle
from spec_nlp import ParsedSpecDoc, parse_ascii_diagrams, parse_spec_doc
from rtlgen.addr_decode_gen import extract_address_slots
from rtlgen.csr_gen import extract_register_specs
from rtlgen.fsm_gen import extract_fsm_states
from rtlgen.irq_ctrl_gen import extract_irq_sources
from rtlgen.spec_to_graph import (
    _extract_bullet_fsms,
    _extract_clocks_and_resets,
    _extract_named_async_fifos,
    _extract_spi_commands,
    _extract_spi_timing_params,
)


class ClockSpec(BaseModel):
    name: str
    max_freq_mhz: Optional[float] = None
    domain_id: str = ""
    description: str = ""


class ResetSpec(BaseModel):
    name: str
    active_low: bool = True
    synchronous: bool = False
    description: str = ""


class PortSpec(BaseModel):
    name: str
    direction: Literal["input", "output", "inout"] = "input"
    width: int = 1
    clock_domain: str = ""
    active_low: bool = False
    description: str = ""
    source: str = "deterministic"


class TimingConstraint(BaseModel):
    symbol: str
    value: float
    unit: str = "ns"
    kind: Literal["min", "typ", "max"] = "min"
    condition: str = ""


class FieldSpec(BaseModel):
    name: str
    msb: int
    lsb: int
    access: str = "RW"
    reset_value: int = 0
    on_write: str = ""
    on_read: str = ""
    description: str = ""


class RegisterSpec(BaseModel):
    name: str
    offset: int
    width: int = 32
    access: str = "RW"
    reset_value: int = 0
    fields: List[FieldSpec] = Field(default_factory=list)
    description: str = ""


class CommandSpec(BaseModel):
    name: str
    opcode: int
    opcode_width: int = 8
    direction: Literal["read", "write", "read_write", "mode", "cmd"] = "cmd"
    payload_width: int = 0
    response_width: int = 0
    guard_condition: str = ""
    description: str = ""


class FsmSpec(BaseModel):
    name: str
    states: List[str] = Field(default_factory=list)
    reset_state: str = ""
    description: str = ""


class DatapathSpec(BaseModel):
    name: str
    kind: str  # fifo_async_gray | fifo_sync | crc32_eth | gearbox_down | gearbox_up | mdio_master | rgmii_ddr_shim | rst_sync | spi_slave_cmd
    width: int = 8
    depth: int = 0
    wr_clock: str = ""
    rd_clock: str = ""
    attrs: Dict[str, Any] = Field(default_factory=dict)


class BehavioralRule(BaseModel):
    id: str
    source_section: str = ""
    trigger: str = ""
    condition: str = ""
    action: str = ""
    obligation: Literal["must", "must_not", "should", "may", "info"] = "must"
    quote: str = ""
    source: str = "deterministic"


class BlockNode(BaseModel):
    id: str
    kind: str
    is_top_module: bool = False
    implementation_mode: Literal["deterministic", "custom_llm"] = "deterministic"
    ports: List[str] = Field(default_factory=list)
    rule_ids: List[str] = Field(default_factory=list)
    description: str = ""


class ConnectionEdge(BaseModel):
    src_block: str
    dst_block: str
    label: str = ""
    is_cdc: bool = False


class UnmappedItem(BaseModel):
    section_id: str = ""
    title: str
    kind: str = "general"
    reason: str = "prose_or_unclaimed"
    excerpt: str = ""
    severity: Literal["info", "warn"] = "info"


class SpecIR(BaseModel):
    """Unified, validated intermediate representation for any hardware spec."""

    module_name: str = "dut"
    source_type: str = "text"
    extractor_used: str = "raw"
    clocks: List[ClockSpec] = Field(default_factory=list)
    resets: List[ResetSpec] = Field(default_factory=list)
    ports: List[PortSpec] = Field(default_factory=list)
    timing_constraints: List[TimingConstraint] = Field(default_factory=list)
    registers: List[RegisterSpec] = Field(default_factory=list)
    commands: List[CommandSpec] = Field(default_factory=list)
    fsms: List[FsmSpec] = Field(default_factory=list)
    datapaths: List[DatapathSpec] = Field(default_factory=list)
    behavioral_rules: List[BehavioralRule] = Field(default_factory=list)
    blocks: List[BlockNode] = Field(default_factory=list)
    connections: List[ConnectionEdge] = Field(default_factory=list)
    unmapped_items: List[UnmappedItem] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)

    def summary(self) -> Dict[str, Any]:
        return {
            "module_name": self.module_name,
            "extractor_used": self.extractor_used,
            "clocks": len(self.clocks),
            "resets": len(self.resets),
            "ports": len(self.ports),
            "timing_constraints": len(self.timing_constraints),
            "registers": len(self.registers),
            "commands": len(self.commands),
            "fsms": len(self.fsms),
            "datapaths": len(self.datapaths),
            "behavioral_rules": len(self.behavioral_rules),
            "blocks": len(self.blocks),
            "connections": len(self.connections),
            "unmapped_items": len(self.unmapped_items),
        }


# Prose arrow port patterns like:
#   MOSI master out slave in µP -> ASIC
#   MISO master in slave out ASIC -> µP
_PROSE_PORT_RE = re.compile(
    r"^\s*([A-Z][A-Z0-9_]{1,12})\s+(.{4,60}?)\s*(?:->|→)\s*(.+?)\s*$",
    re.MULTILINE,
)

_SPI_CMD_DESC_RE = re.compile(
    r"^\s*([A-Z][A-Z0-9_]{1,12})\s+([01]{8})\s+(.+?)\s*$",
    re.MULTILINE,
)


# Bullet-list port patterns like:
#   - clk: input 1-bit system clock
#   * data_o: output [7:0] result bus
_BULLET_PORT_RE = re.compile(
    r"^\s*[-*+]\s*`?([a-zA-Z_][a-zA-Z0-9_]*)`?\s*[:\-]\s*(input|output|inout)\b\s*(?:(\d{1,3})\s*[- ]?bit|\[(\d{1,3})\s*:\s*(\d{1,3})\])?(.*)$",
    re.MULTILINE | re.IGNORECASE,
)


def _extract_prose_ports(text: str) -> List[PortSpec]:
    out: List[PortSpec] = []
    seen = set()
    for m in _PROSE_PORT_RE.finditer(text or ""):
        name = m.group(1).strip()
        desc = m.group(2).strip()
        arrow_dst = m.group(3).strip().upper()
        if name in seen or name in {"NOTE", "TABLE", "FIGURE"}:
            continue
        seen.add(name)
        direction: Literal["input", "output", "inout"] = "input"
        arrow_low = arrow_dst.lower()
        if any(k in arrow_low for k in ("µp", "\u03bcp", "up", "host", "master", "mcu", "cpu")):
            direction = "output"
        active_low = ("low active" in desc.lower()) or ("active low" in desc.lower()) or name.endswith("B") or name.endswith("_N")
        out.append(
            PortSpec(
                name=name.lower(),
                direction=direction,
                width=1,
                active_low=active_low,
                description=f"{desc} (-> {m.group(3).strip()})",
                source="prose_arrow",
            )
        )
    for m in _BULLET_PORT_RE.finditer(text or ""):
        name = m.group(1).strip()
        if name.lower() in {p.name.lower() for p in out}:
            continue
        dir_raw = m.group(2).strip().lower()
        direction = dir_raw if dir_raw in ("input", "output", "inout") else "input"  # type: ignore[assignment]
        if m.group(3):
            width = max(1, int(m.group(3)))
        elif m.group(4) and m.group(5):
            width = max(1, abs(int(m.group(4)) - int(m.group(5))) + 1)
        else:
            width = 1
        desc = (m.group(6) or "").strip()
        active_low = ("active-low" in desc.lower()) or ("active low" in desc.lower()) or name.lower().endswith("_n")
        out.append(
            PortSpec(
                name=name,
                direction=direction,
                width=width,
                active_low=active_low,
                description=desc,
                source="bullet_list",
            )
        )
    return out


def render_spec_ir_top_stub_sv(ir: SpecIR) -> str:
    """Emit a typed, Verilator `-Wall` clean top-level module shell from `SpecIR`.

    Ensures even completely unseen specs with 0 deterministic IP leaves produce a
    valid, port-complete interface shell for `custom_op` LLM synthesis.
    """
    mod = re.sub(r"[^a-zA-Z0-9_]", "_", ir.module_name or "dut").strip("_") or "dut"
    ports: List[PortSpec] = list(ir.ports)
    seen = {p.name.lower() for p in ports}
    for c in ir.clocks:
        if c.name.lower() not in seen:
            ports.insert(0, PortSpec(name=c.name, direction="input", width=1))
            seen.add(c.name.lower())
    for r in ir.resets:
        if r.name.lower() not in seen:
            ports.insert(1 if ports else 0, PortSpec(name=r.name, direction="input", width=1, active_low=r.active_low))
            seen.add(r.name.lower())

    port_lines = []
    out_assigns = []
    in_names = []
    for p in ports:
        wdecl = f"[{p.width - 1}:0] " if p.width > 1 else ""
        port_lines.append(f"  {p.direction:<6} logic {wdecl}{p.name}")
        if p.direction == "output":
            out_assigns.append(f"  assign {p.name} = {p.width}'d0;")
        else:
            in_names.append(p.name)
    unused_lines = (
        [f"  wire _unused_ok = &{{1'b0, {', '.join(in_names)}}};"]
        if in_names
        else []
    )
    return "\n".join([
        f"// Generated by ChipSutra SpecIR top shell ({mod}, {len(ports)} ports; ready for custom_op synthesis).",
        f"module {mod} (",
        ",\n".join(port_lines),
        ");",
        *unused_lines,
        *out_assigns,
        "endmodule",
        "",
    ])


def _extract_commands_with_desc(text: str) -> List[CommandSpec]:
    descs: Dict[str, str] = {}
    for m in _SPI_CMD_DESC_RE.finditer(text or ""):
        descs[m.group(1).upper()] = m.group(3).strip()
    cmds: List[CommandSpec] = []
    for nm, op in _extract_spi_commands(text):
        d = descs.get(nm, "")
        dl = d.lower()
        if "read and write" in dl:
            direction: Literal["read", "write", "read_write", "mode", "cmd"] = "read_write"
        elif "read" in dl:
            direction = "read"
        elif "write" in dl:
            direction = "write"
        elif "mode" in dl or "self test" in dl:
            direction = "mode"
        else:
            direction = "cmd"
        cmds.append(
            CommandSpec(
                name=nm,
                opcode=op,
                opcode_width=8,
                direction=direction,
                description=d,
            )
        )
    return cmds


def _extract_behavioral_rules(doc: ParsedSpecDoc) -> List[BehavioralRule]:
    """Capture explicit `must` / `must_not` / hardware-constraint sentences as traceable rules."""
    rules: List[BehavioralRule] = []
    sec_by_id = {s.id: s for s in doc.sections}
    rid = 0
    for req in getattr(doc, "clauses", []) or []:
        if req.obligation not in ("must", "must_not"):
            continue
        sec = sec_by_id.get(req.section_id)
        if sec and sec.kind in ("electrical_dc", "electrical_ac", "timing_diagram", "diagram"):
            continue
        rid += 1
        rules.append(
            BehavioralRule(
                id=f"BR-{rid:03d}",
                source_section=sec.title if sec else req.section_id,
                action=req.text.strip(),
                obligation=req.obligation,
                quote=req.text.strip()[:260],
                source="deterministic",
            )
        )
    return rules


def _timing_params_to_constraints(tparams: Dict[str, int]) -> List[TimingConstraint]:
    out: List[TimingConstraint] = []
    for k, v in sorted(tparams.items()):
        unit = "ns"
        kind: Literal["min", "typ", "max"] = "min"
        sym = k
        if k.endswith("_NS"):
            sym, unit = k[:-3], "ns"
        elif k.endswith("_US"):
            sym, unit = k[:-3], "us"
        elif k.endswith("_KHZ"):
            sym, unit, kind = k[:-4], "kHz", "max"
        elif k.endswith("_VAL"):
            sym, unit = k[:-4], ""
        out.append(TimingConstraint(symbol=sym, value=float(v), unit=unit, kind=kind))
    return out


def _extract_timing_from_tables(tables: List[Any], raw_text: str) -> List[TimingConstraint]:
    """Extract AC timing constraints from structured `SpecBundle.tables` first (e.g. pdfplumber TBL-05)."""
    out: List[TimingConstraint] = []
    seen = set()
    sym_re = re.compile(r"^T\s*([A-Z]{2,4}\d?)$", re.I)
    for tbl in tables or []:
        h_joined = " ".join(str(h) for h in getattr(tbl, "headers", []) or []).lower()
        if "symbol" not in h_joined or "unit" not in h_joined:
            continue
        for row in getattr(tbl, "rows", []) or []:
            cells = [str(c).strip() for c in row if str(c).strip()]
            if len(cells) < 3:
                continue
            unit_raw = cells[-1].lower().replace("µ", "u")
            if unit_raw not in ("ns", "us", "ms", "ps", "khz", "mhz"):
                continue
            sym = ""
            sym_idx = -1
            for ci, c in enumerate(cells[:-1]):
                m = sym_re.match(c)
                if m:
                    sym = "T" + m.group(1).upper()
                    sym_idx = ci
                    break
            if not sym:
                continue
            nums: List[float] = []
            for c in cells[sym_idx + 1 : -1]:
                try:
                    nums.append(float(c))
                except ValueError:
                    pass
            if not nums:
                continue
            val = nums[-1] if sym in ("TVAL2",) else nums[0]
            if sym == "TLH" and val >= 100:
                key = ("TLH_READ", unit_raw)
                out_sym = "TLH_READ"
                kind: Literal["min", "typ", "max"] = "min"
            else:
                key = (sym, unit_raw)
                out_sym = sym
                kind = "max" if sym in ("TVAL2",) else "min"
            if key in seen:
                continue
            seen.add(key)
            out.append(TimingConstraint(symbol=out_sym, value=val, unit=unit_raw, kind=kind))
    m_sck = re.search(r"maximum\s+spi\s+clock\s+frequency[^\d]{0,20}(\d+)\s*khz", raw_text or "", re.IGNORECASE)
    if m_sck and ("MAX_SCK", "khz") not in seen:
        out.append(TimingConstraint(symbol="MAX_SCK", value=float(m_sck.group(1)), unit="kHz", kind="max"))
    if out:
        return out
    return _timing_params_to_constraints(_extract_spi_timing_params(raw_text))


def build_spec_ir_deterministic(
    source_or_bundle: Union[str, SpecBundle],
    *,
    top_name: str = "dut",
) -> SpecIR:
    """Build a validated `SpecIR` deterministically (0 LLM tokens)."""
    bundle = source_or_bundle if isinstance(source_or_bundle, SpecBundle) else load_spec_bundle(source_or_bundle)
    doc = parse_spec_doc(bundle.clean_text)

    clks, rsts = _extract_clocks_and_resets(doc)
    low = (doc.raw_text or "").lower()

    ir = SpecIR(
        module_name=re.sub(r"[^a-zA-Z0-9_]", "_", top_name or "dut").strip("_") or "dut",
        source_type=bundle.source_type,
        extractor_used=bundle.extractor_used,
        clocks=[ClockSpec(name=c, domain_id=c) for c in clks],
        resets=[ResetSpec(name=r, active_low=r.endswith("_n") or r.endswith("n")) for r in rsts],
        ports=_extract_prose_ports(bundle.clean_text),
        commands=_extract_commands_with_desc(bundle.clean_text),
        timing_constraints=_extract_timing_from_tables(bundle.tables, bundle.clean_text),
        behavioral_rules=_extract_behavioral_rules(doc),
        warnings=list(bundle.warnings),
    )

    claimed_kinds = set()

    # Registers
    regs = extract_register_specs(doc)
    if regs:
        claimed_kinds.add("registers")
        for r in regs:
            fspecs = [
                FieldSpec(
                    name=f.name,
                    msb=f.msb,
                    lsb=f.lsb,
                    access=f.access,
                    reset_value=f.reset,
                )
                for f in getattr(r, "fields", []) or []
            ]
            ir.registers.append(
                RegisterSpec(
                    name=r.name,
                    offset=r.offset,
                    width=getattr(r, "width", 32),
                    access=getattr(r, "access", "RW"),
                    reset_value=getattr(r, "reset", 0),
                    fields=fspecs,
                )
            )
        ir.blocks.append(BlockNode(id=f"{ir.module_name}_csr_bank", kind="csr_bank"))

    # Address slots / IRQs
    if extract_address_slots(doc):
        claimed_kinds.add("address_map")
        ir.blocks.append(BlockNode(id=f"{ir.module_name}_addr_decode", kind="addr_decode"))
    if extract_irq_sources(doc):
        claimed_kinds.add("interrupts")
        ir.blocks.append(BlockNode(id=f"{ir.module_name}_irq_ctrl", kind="irq_ctrl"))

    # FSMs (table + bullet)
    tbl_states = extract_fsm_states(doc)
    bullet_fsms = _extract_bullet_fsms(doc)
    if tbl_states:
        claimed_kinds.add("fsm")
        names = [s.name for s in tbl_states]
        ir.fsms.append(FsmSpec(name="fsm", states=names, reset_state=names[0]))
        ir.blocks.append(BlockNode(id=f"{ir.module_name}_fsm", kind="fsm"))
    for fsm_name, st_list in bullet_fsms:
        claimed_kinds.add("fsm")
        names = [s.name for s in st_list]
        ir.fsms.append(FsmSpec(name=fsm_name, states=names, reset_state=names[0] if names else ""))
        ir.blocks.append(BlockNode(id=f"{ir.module_name}_{fsm_name}", kind="fsm"))

    # Async FIFOs
    for fifo_name, depth, width in _extract_named_async_fifos(doc.raw_text):
        ir.datapaths.append(
            DatapathSpec(
                name=fifo_name,
                kind="fifo_async_gray",
                width=int(width),
                depth=int(depth),
                wr_clock=clks[0],
                rd_clock=clks[1] if len(clks) > 1 else clks[0],
            )
        )
        ir.blocks.append(BlockNode(id=f"{ir.module_name}_{fifo_name}", kind="fifo_async_gray"))

    # SPI command slave
    if ir.commands and "spi" in low and "slave" in low:
        claimed_kinds.add("commands")
        ir.datapaths.append(DatapathSpec(name="spi_slave_cmd", kind="spi_slave_cmd", width=8))
        ir.blocks.append(BlockNode(id=f"{ir.module_name}_spi_slave_cmd", kind="spi_slave_cmd"))

    # ASCII block diagrams
    for diag in parse_ascii_diagrams(doc.raw_text):
        for b in diag.get("boxes", []):
            if not any(x.id == b for x in ir.blocks):
                ir.blocks.append(BlockNode(id=str(b), kind="diagram_block", implementation_mode="custom_llm"))
        for e in diag.get("edges", []):
            if isinstance(e, dict):
                ir.connections.append(
                    ConnectionEdge(
                        src_block=str(e.get("src", "")),
                        dst_block=str(e.get("dst", "")),
                        label=str(e.get("label", "")),
                        is_cdc=bool(e.get("cdc", False)),
                    )
                )

    # Mark top node
    ir.blocks.insert(0, BlockNode(id=ir.module_name, kind="top_wrapper", is_top_module=True))

    # Track unmapped/prose sections explicitly (never silently drop!)
    skip_kinds = {"overview", "metadata", "electrical_dc", "electrical_ac", "timing_diagram", "diagram", "verification"}
    for sec in doc.sections:
        sk = (sec.kind or "general").lower()
        if sk in skip_kinds or sk in claimed_kinds:
            continue
        if sk == "ports" and ir.ports:
            continue
        body = (sec.raw_text or "").strip()
        if sec.title and body:
            ir.unmapped_items.append(
                UnmappedItem(
                    section_id=sec.id,
                    title=sec.title,
                    kind=sk,
                    reason="prose_or_unclaimed",
                    excerpt=" ".join(body.splitlines()[:3])[:320],
                )
            )
    return ir
