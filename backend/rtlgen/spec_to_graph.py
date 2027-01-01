"""Automatic Spec -> `DataflowGraph` builder (`Phase 1` of end-to-end auto RTL).

Bridges `spec_nlp.ParsedSpecDoc` and `rtlgen.datapath_graph.DataflowGraph`:
  1. `build_graph_from_spec()`: deterministically extracts M1-M5 leaves
     (`csr_bank`, `addr_decode`, `irq_ctrl`, `fsm`) plus common datapath blocks
     (`skid_buf`, `fifo_sync`, `fifo_async_gray`, `shift_reg`, `lfsr`) and clock/
     reset domains from any markdown/prose specification (0 LLM tokens).
  2. `auto_bind_csr_and_irq()`: wires matching CSR sideband ports and IRQ source
     events into explicit `DataflowEdge`s inside the graph.
  3. `augment_graph_with_custom_nodes()`: optional narrow JSON graph-plan LLM
     pass for sections not claimed by deterministic extractors, validated via
     `graph.validate()` before any RTL is emitted.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from rtlgen.addr_decode_gen import extract_address_slots
from rtlgen.csr_gen import extract_register_specs
from rtlgen.datapath_graph import (
    _SUPPORTED_KINDS,
    DataflowGraph,
    _clean_ident,
)
from rtlgen.fsm_gen import FsmStateSpec, extract_fsm_states
from rtlgen.irq_ctrl_gen import extract_irq_sources
from spec_nlp import ParsedSpecDoc, parse_spec_doc

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_CLK_NAME_RE = re.compile(r"\b((?:[a-z]+_)?(?:p|s|m|wr_|rd_|sys_|ref_)?clk(?:_[a-z0-9]+)?)\b", re.IGNORECASE)
_RST_NAME_RE = re.compile(r"\b((?:[a-z]+_)?(?:p|s|m|wr_|rd_|sys_)?re?se?t(?:_n|n|_b)?)\b", re.IGNORECASE)
_WIDTH_RE = re.compile(r"\b(\d{1,3})\s*[- ]?bit\b", re.IGNORECASE)
_DEPTH_RE = re.compile(r"\bdepth\s*[=:]?\s*(\d{1,4})\b|\b(\d{1,4})\s*[- ]?entry\b", re.IGNORECASE)
_NAMED_ASYNC_FIFO_RE = re.compile(
    r"\b([A-Za-z]{2,8})\s+Async\s+FIFO\b[^\n(]*?\((\d{1,4})\s*[xX×]\s*(\d{1,3})\s*b?\)",
    re.IGNORECASE,
)
_BOX_FIFO_LABEL_RE = re.compile(r"\|\s*([A-Za-z]{2,8})\s+Async\s+FIFO\s*\|", re.IGNORECASE)
_BOX_FIFO_DIM_RE = re.compile(r"\|\s*\(\s*(\d{1,4})\s*[xX×]\s*(\d{1,3})\s*b?\s*\)\s*\|")
_BULLET_FSM_HDR_RE = re.compile(r"\b(TX|RX|[A-Z]{2,8})\s+MAC\s+Finite\s+State\s+Machine\b|\bFinite\s+State\s+Machine\b|\bFSM\b", re.IGNORECASE)
_BULLET_STATE_RE = re.compile(r"^\s*[•\-*]\s*([A-Z][A-Z0-9_]{1,20})\s*:")


def _extract_named_async_fifos(text: str) -> List[Tuple[str, int, int]]:
    """Return unique `(label, depth, width)` tuples from prose and ASCII-box diagrams."""
    out: List[Tuple[str, int, int]] = []
    seen = set()
    for m in _NAMED_ASYNC_FIFO_RE.finditer(text or ""):
        lbl = m.group(1).lower()
        d = max(4, int(m.group(2)))
        w = max(1, int(m.group(3)))
        if lbl not in seen:
            seen.add(lbl)
            out.append((lbl, d, w))
    # Multi-column ASCII diagram boxes: pair labels on line i with dimensions on line i+1.
    lines = (text or "").splitlines()
    for i in range(len(lines) - 1):
        lbls = [m.group(1).lower() for m in _BOX_FIFO_LABEL_RE.finditer(lines[i])]
        if not lbls:
            continue
        dims = [(max(4, int(m.group(1))), max(1, int(m.group(2)))) for m in _BOX_FIFO_DIM_RE.finditer(lines[i + 1])]
        for lbl, (d, w) in zip(lbls, dims):
            if lbl not in seen:
                seen.add(lbl)
                out.append((lbl, d, w))
    return out


def _extract_bullet_fsms(doc: ParsedSpecDoc) -> List[Tuple[str, List[FsmStateSpec]]]:
    """Extract bullet-list FSMs (`• IDLE: ...`, `• PREAMBLE: ...`) from prose sections."""
    results: List[Tuple[str, List[FsmStateSpec]]] = []
    for sec in doc.sections:
        lines = (sec.raw_text or "").splitlines()
        i = 0
        while i < len(lines):
            hm = _BULLET_FSM_HDR_RE.search(lines[i])
            if hm and ("Finite State Machine" in lines[i] or "FSM" in lines[i]):
                raw_tag = (hm.group(1) or "").lower()
                states: List[str] = []
                j = i + 1
                while j < len(lines):
                    sm = _BULLET_STATE_RE.match(lines[j])
                    if sm:
                        st = sm.group(1).upper()
                        st_name = st if st.startswith("ST_") else f"ST_{st}"
                        if st_name not in states:
                            states.append(st_name)
                        j += 1
                    elif not lines[j].strip():
                        if states:
                            break
                        j += 1
                    else:
                        if states:
                            break
                        j += 1
                if len(states) >= 2:
                    specs = [
                        FsmStateSpec(name=st, transitions=[states[(idx + 1) % len(states)]])
                        for idx, st in enumerate(states)
                    ]
                    results.append((raw_tag or f"fsm{len(results) + 1}", specs))
                    i = j
                    continue
            i += 1
    return results


def _extract_clocks_and_resets(doc: ParsedSpecDoc) -> Tuple[List[str], List[str]]:
    text = doc.raw_text or ""
    clks: List[str] = []
    for m in _CLK_NAME_RE.finditer(text):
        c = m.group(1).lower()
        if c not in clks and c not in ("clk_div",):
            clks.append(c)
    rsts: List[str] = []
    for m in _RST_NAME_RE.finditer(text):
        r = m.group(1).lower()
        if r not in rsts and r in ("rst_n", "rstn", "presetn", "aresetn", "wr_rst_n", "rd_rst_n", "rst_b_n", "rst"):
            rsts.append(r)
    if not clks:
        clks = ["clk"]
    if not rsts:
        rsts = ["presetn" if "pclk" in clks else "rst_n"]
    return clks, rsts


def _guess_width(text: str, default: int = 8) -> int:
    m = _WIDTH_RE.search(text or "")
    if m:
        val = int(m.group(1))
        if 1 <= val <= 256:
            return val
    return default


def _guess_depth(text: str, default: int = 8) -> int:
    m = _DEPTH_RE.search(text or "")
    if m:
        val = int(m.group(1) or m.group(2))
        if 2 <= val <= 1024:
            return val
    return default


def _extract_port_rows(doc: ParsedSpecDoc) -> List[Dict[str, Any]]:
    """Extract normalized port rows from markdown Interface / Ports tables."""
    ports: List[Dict[str, Any]] = []
    seen = set()
    for tbl in doc.tables:
        hdrs = [h.lower().strip() for h in tbl.headers]
        if not any("port" in h or "signal" in h for h in hdrs):
            continue
        if not any("dir" in h for h in hdrs):
            continue
        for row in tbl.rows:
            raw_name = row.get(tbl.headers[0], "")
            name = _clean_ident(raw_name.strip("` "), "")
            if not name or name in seen:
                continue
            dir_val = ""
            width_val = 1
            clk_val = ""
            for h, v in row.items():
                hl = h.lower()
                if "dir" in hl:
                    dir_val = v.lower().strip()
                elif "width" in hl:
                    wm = re.search(r"\d+", v)
                    if wm:
                        width_val = max(1, int(wm.group(0)))
                elif "clock" in hl:
                    cm = _CLK_NAME_RE.search(v)
                    if cm:
                        clk_val = cm.group(1).lower()
            if "in" in dir_val:
                d = "input"
            elif "out" in dir_val:
                d = "output"
            else:
                continue
            seen.add(name)
            ports.append({"name": name, "dir": d, "width": width_val, "clock": clk_val})
    return ports


def auto_bind_csr_and_irq(graph: DataflowGraph) -> List[Dict[str, str]]:
    """Auto-wire matching CSR sideband signals to FSM / IRQ nodes when present."""
    bindings: List[Dict[str, str]] = []
    nmap = graph.node_map()
    csr_nodes = [n for n in graph.nodes if n.kind == "csr_bank"]
    irq_nodes = [n for n in graph.nodes if n.kind == "irq_ctrl"]
    fsm_nodes = [n for n in graph.nodes if n.kind == "fsm"]

    for csr in csr_nodes:
        regs = csr.attrs.get("regs", [])
        for r in regs:
            for f in getattr(r, "fields", []):
                fname = f.name.lower()
                acc = (f.access or "").upper()
                if acc == "W1P" and fsm_nodes:
                    fsm = fsm_nodes[0]
                    if any(k in fname for k in ("start", "go", "trig", "enable", "step")):
                        port_name = f"w1p_{r.name.lower()}_{fname}"
                        graph.add_edge(csr.id, fsm.id, port="step_en", width=1, label=port_name)
                        bindings.append({"src": csr.id, "dst": fsm.id, "port": "step_en", "signal": port_name})
                if acc == "W1C" and irq_nodes:
                    irq = irq_nodes[0]
                    for src in irq.attrs.get("sources", []):
                        if src.event.lower() in fname or fname in src.event.lower():
                            port_name = f"hw_set_{r.name.lower()}_{fname}"
                            graph.add_edge(irq.id, csr.id, port=port_name, width=1, label=src.event)
                            bindings.append({"src": irq.id, "dst": csr.id, "port": port_name, "signal": src.event})
    # Prevent unused variable warning for future lookups
    _ = nmap
    return bindings


_SPI_CMD_LINE_RE = re.compile(r"^\s*([A-Z][A-Z0-9_]{1,12})\s+([01]{8})\b", re.MULTILINE)


def _extract_spi_commands(text: str) -> List[Tuple[str, int]]:
    """Extract `(NAME, opcode)` tuples from SPI command tables like `RDAX 00010000`."""
    out: List[Tuple[str, int]] = []
    seen = set()
    for m in _SPI_CMD_LINE_RE.finditer(text or ""):
        nm = m.group(1).upper()
        op = int(m.group(2), 2)
        if nm in seen:
            continue
        seen.add(nm)
        out.append((nm, op))
    return out


_SPI_TIMING_RE = re.compile(
    r"\b(TLS1|TLS2|TSET|THOL|TVAL1|TVAL2|TLZ|TLH|TCL|TCH)\b[^\n]{0,30}?(\d+)\s*(ns|µs|us|ms)?",
    re.IGNORECASE,
)


def _extract_spi_timing_params(text: str) -> Dict[str, int]:
    """Extract numeric AC timing parameters (e.g. `TLS1 120 ns`, `TLH 150 µs`)."""
    out: Dict[str, int] = {}
    for m in _SPI_TIMING_RE.finditer(text or ""):
        sym = m.group(1).upper()
        val = int(m.group(2))
        unit = (m.group(3) or "").lower().replace("µ", "u")
        if sym == "TLH" and val >= 100:
            out["TLH_READ_US"] = val
        elif unit == "us":
            out[f"{sym}_US"] = val
        elif unit == "ns":
            out[f"{sym}_NS"] = val
        elif sym not in out:
            out[f"{sym}_VAL"] = val
    m_sck = re.search(r"maximum\s+spi\s+clock\s+frequency[^\d]{0,20}(\d+)\s*khz", text or "", re.IGNORECASE)
    if m_sck:
        out["MAX_SCK_KHZ"] = int(m_sck.group(1))
    return out


def build_graph_from_spec(
    spec_text_or_doc: str | ParsedSpecDoc,
    *,
    top_name: str = "dut",
    sideband_csr: bool = True,
    auto_cdc: bool = True,
    timing_params_override: Optional[Dict[str, int]] = None,
) -> Tuple[DataflowGraph, Dict[str, Any]]:
    """Deterministically build a `DataflowGraph` from a markdown/prose spec."""
    doc = spec_text_or_doc if isinstance(spec_text_or_doc, ParsedSpecDoc) else parse_spec_doc(spec_text_or_doc)
    base = _clean_ident(top_name or "dut", "dut")
    g = DataflowGraph(module_name=base)

    clks, rsts = _extract_clocks_and_resets(doc)
    primary_clk = clks[0]
    primary_rst = rsts[0]
    low = (doc.raw_text or "").lower()

    claimed_kinds: List[str] = []
    det_leaves: List[str] = []

    # 1. M1-M5 structured table extractors
    regs = extract_register_specs(doc)
    if regs:
        nm = f"{base}_csr_bank"
        max_off = max((r.offset for r in regs), default=0)
        csr_aw = 8 if max_off <= 0xFF else (12 if max_off <= 0xFFF else (16 if max_off <= 0xFFFF else 32))
        g.add_node(nm, "csr_bank", width=32, addr_width=csr_aw, clock=primary_clk, reset=primary_rst, regs=regs, sideband=sideband_csr)
        claimed_kinds.append("registers")
        det_leaves.append(nm)

    slots = extract_address_slots(doc)
    if slots:
        nm = f"{base}_addr_decode"
        g.add_node(nm, "addr_decode", width=32, clock=primary_clk, reset=primary_rst, slots=slots)
        claimed_kinds.append("address_map")
        det_leaves.append(nm)

    irq_w, irq_srcs = extract_irq_sources(doc)
    if irq_srcs:
        nm = f"{base}_irq_ctrl"
        g.add_node(nm, "irq_ctrl", width=irq_w, irq_width=irq_w, clock=primary_clk, reset=primary_rst, sources=irq_srcs)
        claimed_kinds.append("interrupts")
        det_leaves.append(nm)

    states = extract_fsm_states(doc)
    if len(states) >= 2:
        nm = f"{base}_fsm"
        g.add_node(nm, "fsm", width=max(1, (len(states) - 1).bit_length()), clock=primary_clk, reset=primary_rst, states=states)
        claimed_kinds.append("fsm")
        det_leaves.append(nm)
    else:
        bullet_fsms = _extract_bullet_fsms(doc)
        for tag, b_states in bullet_fsms:
            nm = f"{base}_{_clean_ident(tag, 'fsm')}_fsm"
            fclk = next((c for c in clks if tag in c), primary_clk)
            g.add_node(nm, "fsm", width=max(1, (len(b_states) - 1).bit_length()), clock=fclk, reset=primary_rst, states=b_states)
            det_leaves.append(nm)
        if bullet_fsms:
            claimed_kinds.append("fsm")

    # 2. DG-2 datapath block detectors (keyword + width/depth extraction)
    if any(k in low for k in ("skid buffer", "skid_buf", "elastic storage", "zero-bubble pipeline cut")):
        w = _guess_width(doc.raw_text, default=32)
        nm = f"{base}_skid_buf"
        g.add_node(nm, "skid_buf", width=w, clock=primary_clk, reset=primary_rst)
        claimed_kinds.append("skid_buf")
        det_leaves.append(nm)

    named_afifos = _extract_named_async_fifos(doc.raw_text)
    if named_afifos:
        for lbl, d, w in named_afifos:
            rd_clk = next((c for c in clks if lbl in c), (clks[1] if len(clks) > 1 else primary_clk))
            rd_rst = rsts[1] if len(rsts) > 1 else primary_rst
            nm = f"{base}_{lbl}_fifo_async"
            g.add_node(nm, "fifo_async_gray", width=w, depth=d, clock=rd_clk, reset=rd_rst, src_clock=primary_clk, src_reset=primary_rst)
            det_leaves.append(nm)
        claimed_kinds.append("fifo_async_gray")
    elif any(k in low for k in ("async fifo", "asynchronous fifo", "gray fifo", "fifo_async_gray", "gray-coded")):
        w = _guess_width(doc.raw_text, default=8)
        d = _guess_depth(doc.raw_text, default=4)
        rd_clk = clks[1] if len(clks) > 1 else primary_clk
        rd_rst = rsts[1] if len(rsts) > 1 else primary_rst
        nm = f"{base}_fifo_async"
        g.add_node(nm, "fifo_async_gray", width=w, depth=d, clock=rd_clk, reset=rd_rst, src_clock=primary_clk, src_reset=primary_rst)
        claimed_kinds.append("fifo_async_gray")
        det_leaves.append(nm)
    elif any(k in low for k in ("sync fifo", "synchronous fifo", "fifo_sync")):
        w = _guess_width(doc.raw_text, default=8)
        d = _guess_depth(doc.raw_text, default=8)
        nm = f"{base}_fifo_sync"
        g.add_node(nm, "fifo_sync", width=w, depth=d, clock=primary_clk, reset=primary_rst)
        claimed_kinds.append("fifo_sync")
        det_leaves.append(nm)

    if any(k in low for k in ("shift register", "shift_reg", "shift_core", "piso", "sipo")):
        w = _guess_width(doc.raw_text, default=8)
        direction = "right" if "lsb-first" in low or "shift right" in low else "left"
        nm = f"{base}_shift_reg"
        g.add_node(nm, "shift_reg", width=w, direction=direction, clock=primary_clk, reset=primary_rst)
        claimed_kinds.append("shift_reg")
        det_leaves.append(nm)

    if any(k in low for k in ("lfsr", "prbs")):
        w = 15 if "prbs15" in low else (7 if "prbs7" in low else _guess_width(doc.raw_text, default=8))
        nm = f"{base}_lfsr"
        g.add_node(nm, "lfsr", width=w, clock=primary_clk, reset=primary_rst)
        claimed_kinds.append("lfsr")
        det_leaves.append(nm)

    if any(k in low for k in ("crc-32", "crc32", "0x04c11db7", "0xedb88320")):
        nm = f"{base}_crc32"
        g.add_node(nm, "crc32_eth", width=32, clock=primary_clk, reset=primary_rst)
        claimed_kinds.append("crc32_eth")
        det_leaves.append(nm)

    if any(k in low for k in ("32-to-8", "32b -> 8b", "32b->8b", "tx gearbox")):
        nm = f"{base}_tx_gearbox"
        g.add_node(nm, "gearbox_down", width=8, in_width=32, out_width=8, clock=primary_clk, reset=primary_rst)
        claimed_kinds.append("gearbox_down")
        det_leaves.append(nm)

    if any(k in low for k in ("8-to-32", "8b -> 32b", "8b->32b", "rx gearbox")):
        nm = f"{base}_rx_gearbox"
        g.add_node(nm, "gearbox_up", width=32, in_width=8, out_width=32, clock=primary_clk, reset=primary_rst)
        claimed_kinds.append("gearbox_up")
        det_leaves.append(nm)

    if any(k in low for k in ("rst_sync", "reset synchronizer", "2-stage synchronizer")):
        nm = f"{base}_rst_sync"
        g.add_node(nm, "rst_sync", width=1, stages=2, clock=primary_clk, reset=primary_rst)
        claimed_kinds.append("rst_sync")
        det_leaves.append(nm)

    if any(k in low for k in ("mdio master", "mdio_master", "clause-22", "phy management (mdio)")):
        nm = f"{base}_mdio_master"
        g.add_node(nm, "mdio_master", width=16, clk_div=25, clock=primary_clk, reset=primary_rst)
        claimed_kinds.append("mdio_master")
        det_leaves.append(nm)

    if any(k in low for k in ("rgmii v2.0 ddr", "rgmii_ddr_shim", "oddr / iddr", "oddr/iddr")):
        nm = f"{base}_rgmii_ddr_shim"
        g.add_node(nm, "rgmii_ddr_shim", width=8, clock=primary_clk, reset=primary_rst)
        claimed_kinds.append("rgmii_ddr_shim")
        det_leaves.append(nm)

    spi_cmds = _extract_spi_commands(doc.raw_text)
    if spi_cmds and "spi" in low and "slave" in low:
        nm = f"{base}_spi_slave_cmd"
        tparams = dict(timing_params_override) if timing_params_override else _extract_spi_timing_params(doc.raw_text)
        g.add_node(
            nm,
            "spi_slave_cmd",
            width=8,
            commands=spi_cmds,
            timing_params=tparams,
            clock="sck",
            sys_clk=primary_clk,
            reset=primary_rst,
        )
        claimed_kinds.append("spi_slave_cmd")
        det_leaves.append(nm)

    # 3. Auto-bind CSR sideband <-> FSM / IRQ
    bindings = auto_bind_csr_and_irq(g)

    # 4. Identify unclaimed sections for optional custom_op LLM graph-plan
    sec_has_table = {t.section_id for t in doc.tables}
    unclaimed_sections: List[Dict[str, str]] = []
    for sec in doc.sections:
        sk = (sec.kind or "").lower()
        if sk in ("overview", "metadata", "interface", "ports", "verification", "glossary"):
            continue
        if sk in claimed_kinds:
            continue
        title = (sec.title or "").strip()
        body = (sec.raw_text or "").strip()
        if title and (body or sec.id in sec_has_table):
            unclaimed_sections.append({
                "title": title,
                "kind": sk or "general",
                "summary": " ".join(body.splitlines()[:4])[:400],
            })

    # 5. Auto-CDC insertion (DG-3)
    cdc_inserted = g.insert_cdc_synchronizers() if auto_cdc else []
    issues = g.validate()

    report: Dict[str, Any] = {
        "top_name": base,
        "clocks": clks,
        "resets": rsts,
        "claimed_kinds": claimed_kinds,
        "deterministic_leaves": det_leaves,
        "auto_bindings": bindings,
        "cdc_inserted": cdc_inserted,
        "unclaimed_sections": unclaimed_sections,
        "ports_detected": len(_extract_port_rows(doc)),
        "diagrams": doc.diagrams,
        "issues": issues,
        "node_count": len(g.nodes),
        "edge_count": len(g.edges),
    }
    return g, report


def _parse_json_obj(raw: str) -> Optional[Dict[str, Any]]:
    m = _JSON_BLOCK_RE.search(raw or "")
    text = m.group(1) if m else (raw or "")
    text = text.strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def augment_graph_with_custom_nodes(
    graph: DataflowGraph,
    unclaimed_sections: List[Dict[str, str]],
    llm_fn: Callable[[str], str],
    *,
    auto_cdc: bool = True,
) -> Dict[str, Any]:
    """Ask `llm_fn` for a narrow JSON graph plan covering unclaimed spec sections."""
    if not unclaimed_sections:
        return {"added_nodes": [], "added_edges": [], "cdc_inserted": [], "valid": True, "issues": graph.validate()}

    existing = [{"id": n.id, "kind": n.kind, "width": n.width, "clock": n.clock} for n in graph.nodes]
    prompt = "\n".join([
        "Return ONLY a JSON object with keys `nodes` and `edges` to cover the unclaimed spec sections below.",
        "Schema:",
        '  {"nodes": [{"id": "snake_case", "kind": "custom_op|reg|counter|op_and|op_or|op_xor|mux2|input|output", "width": 8, "clock": "clk", "reset": "rst_n", "req_id": "REQ-NNN", "req_clause": "..."}],',
        '   "edges": [{"src": "id", "dst": "id", "port": "in|a|b|d|en|sel", "label": ""}]}',
        f"Existing nodes: {json.dumps(existing)}",
        f"Unclaimed sections: {json.dumps(unclaimed_sections[:12])}",
    ])
    raw = llm_fn(prompt)
    plan = _parse_json_obj(raw)
    if not plan:
        return {"added_nodes": [], "added_edges": [], "cdc_inserted": [], "valid": False, "issues": [{"kind": "invalid_graph_json"}]}

    nmap = graph.node_map()
    added_nodes: List[str] = []
    for nd in plan.get("nodes", []) or []:
        if not isinstance(nd, dict):
            continue
        nid = _clean_ident(str(nd.get("id", "")), "")
        kind = str(nd.get("kind", "custom_op")).strip()
        if not nid or nid in nmap or kind not in _SUPPORTED_KINDS:
            continue
        attrs = {}
        if nd.get("req_id"):
            attrs["req_id"] = str(nd["req_id"])
        if nd.get("req_clause"):
            attrs["req_clause"] = str(nd["req_clause"])
        if nd.get("out_port"):
            attrs["out_port"] = str(nd["out_port"])
        node = graph.add_node(
            nid,
            kind,
            width=max(1, int(nd.get("width", 1))),
            clock=str(nd.get("clock", "")),
            reset=str(nd.get("reset", "")),
            **attrs,
        )
        nmap[nid] = node
        added_nodes.append(nid)

    added_edges: List[Tuple[str, str]] = []
    for ed in plan.get("edges", []) or []:
        if not isinstance(ed, dict):
            continue
        src = _clean_ident(str(ed.get("src", "")), "")
        dst = _clean_ident(str(ed.get("dst", "")), "")
        if src in nmap and dst in nmap:
            graph.add_edge(src, dst, port=str(ed.get("port", "in")), label=str(ed.get("label", "")))
            added_edges.append((src, dst))

    cdc_inserted = graph.insert_cdc_synchronizers() if auto_cdc else []
    issues = graph.validate()
    fatal = [i for i in issues if i["kind"] in ("dangling_edge", "unsupported_node_kind", "duplicate_node_id")]
    return {
        "added_nodes": added_nodes,
        "added_edges": added_edges,
        "cdc_inserted": cdc_inserted,
        "valid": len(fatal) == 0,
        "issues": issues,
    }
