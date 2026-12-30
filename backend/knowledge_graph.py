"""Lightweight pure-Python VLSI Knowledge Graph (GraphRAG).

Moves structured domain knowledge (protocols, ports, decomposition sub-blocks,
verified RTL templates, formal SVA invariants, and Verilator fail->fix rules)
out of dense LLM weights into an explicit, zero-cost nodes-and-edges graph.

No external database or extra RAM is required; traversals complete in < 1 ms.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple


@dataclass(frozen=True)
class KGNode:
    id: str
    kind: str  # protocol | port | subblock | template | invariant | verilator_code | fix_pattern
    label: str
    summary: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class KGEdge:
    src: str
    rel: str  # HAS_PORT | DECOMPOSES_INTO | USES_TEMPLATE | HAS_INVARIANT | FIXED_BY | RELATED_TO
    dst: str


class KnowledgeGraph:
    """Directed labeled graph for ChipSutra agentic retrieval."""

    def __init__(self) -> None:
        self._nodes: Dict[str, KGNode] = {}
        self._out: Dict[str, List[KGEdge]] = {}
        self._in: Dict[str, List[KGEdge]] = {}

    def add_node(
        self,
        node_id: str,
        kind: str,
        label: str,
        summary: str = "",
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        node = KGNode(id=node_id, kind=kind, label=label, summary=summary, meta=dict(meta or {}))
        self._nodes[node_id] = node
        self._out.setdefault(node_id, [])
        self._in.setdefault(node_id, [])

    def add_edge(self, src: str, rel: str, dst: str) -> None:
        if src not in self._nodes or dst not in self._nodes:
            raise KeyError(f"Edge references unknown node: {src} -[{rel}]-> {dst}")
        edge = KGEdge(src=src, rel=rel, dst=dst)
        self._out[src].append(edge)
        self._in[dst].append(edge)

    def get_node(self, node_id: str) -> Optional[KGNode]:
        return self._nodes.get(node_id)

    def neighbors(
        self,
        node_id: str,
        rel: Optional[str] = None,
        *,
        depth: int = 1,
    ) -> List[KGNode]:
        if node_id not in self._nodes or depth < 1:
            return []
        visited: Set[str] = {node_id}
        frontier: List[str] = [node_id]
        found: List[KGNode] = []
        for _ in range(depth):
            nxt: List[str] = []
            for cur in frontier:
                for edge in self._out.get(cur, ()):
                    if rel is not None and edge.rel != rel:
                        continue
                    if edge.dst in visited:
                        continue
                    visited.add(edge.dst)
                    found.append(self._nodes[edge.dst])
                    nxt.append(edge.dst)
            frontier = nxt
            if not frontier:
                break
        return found

    def edges_from(self, node_id: str, rel: Optional[str] = None) -> List[KGEdge]:
        edges = self._out.get(node_id, ())
        if rel is None:
            return list(edges)
        return [e for e in edges if e.rel == rel]

    def stats(self) -> Dict[str, Any]:
        node_types: Dict[str, int] = {}
        for n in self._nodes.values():
            node_types[n.kind] = node_types.get(n.kind, 0) + 1
        edge_types: Dict[str, int] = {}
        total_edges = 0
        for edges in self._out.values():
            for e in edges:
                total_edges += 1
                edge_types[e.rel] = edge_types.get(e.rel, 0) + 1
        return {
            "node_count": len(self._nodes),
            "edge_count": total_edges,
            "node_types": node_types,
            "edge_types": edge_types,
        }

    def lookup_protocol(
        self,
        spec_text: str = "",
        port_names: Optional[Iterable[str]] = None,
    ) -> List[str]:
        """Identify matching protocol node IDs from spec text and/or port names."""
        text = (spec_text or "").lower()
        ports = {str(p).strip().lower() for p in (port_names or ())}
        matched: List[str] = []

        def _add(pid: str) -> None:
            if pid in self._nodes and pid not in matched:
                matched.append(pid)

        # Distinguish AXI3 (WID / 4-bit AWLEN) from AXI4 and AXI-Lite carefully.
        if (
            any(p == "wid" or p.endswith("_wid") for p in ports)
            or re.search(r"\baxi[-_ ]?3\b", text)
        ):
            _add("proto:axi3")
        elif re.search(r"\baxi[34]?[-_ ]?lite\b", text) or (
            {"awvalid", "awready", "wvalid", "wready", "arvalid", "arready"} <= ports
            and not any(p.endswith(("awlen", "arlen", "wid")) for p in ports)
        ):
            _add("proto:axi4_lite")
        elif re.search(r"\baxi[-_ ]?4\b", text) or any(p.endswith(("awlen", "arlen")) for p in ports):
            _add("proto:axi4")

        if re.search(r"\baxi[-_ ]?s(?:tream)?\b", text) or any(
            p.endswith(("tvalid", "tready", "tdata")) for p in ports
        ):
            _add("proto:axis")
        if re.search(r"\bapb[34]?\b", text) or {"psel", "penable"} <= ports:
            _add("proto:apb")
        if re.search(r"\bspi\b", text) or {"sclk", "mosi", "miso"} <= ports:
            _add("proto:spi")
        if re.search(r"\buart\b", text):
            _add("proto:uart")
        if re.search(r"\bi2c\b", text):
            _add("proto:i2c")
        if re.search(r"\bfifo\b", text) or {"wr_en", "rd_en", "full", "empty"} <= ports:
            _add("proto:fifo_sync")
        if re.search(r"\bcdc\b|\bsynchroni[sz]er\b|\bmulti[- ]?clock\b|\basync\s+fifo\b", text):
            _add("proto:cdc")
        if re.search(r"\bpcie\b", text):
            _add("proto:pcie")
        if re.search(r"\bcxl\b", text):
            _add("proto:cxl")
        if re.search(r"\bchi\b|\bace\b", text):
            _add("proto:chi")
        if re.search(r"\bddr[45]?\b|\blpddr\b|\bhbm\b", text):
            _add("proto:ddr")
        return matched

    def lookup_verilator_fix(self, code: str) -> Optional[str]:
        """Return the concise fix text linked to a Verilator diagnostic code."""
        norm = str(code or "").strip().upper()
        # Normalize e.g. "%Warning-IMPLICIT" or "%Error-BLKANDNBLK" -> "IMPLICIT" / "BLKANDNBLK"
        m = re.search(r"([A-Z0-9_]+)$", norm)
        if not m:
            return None
        node_id = f"vcode:{m.group(1)}"
        fixes = self.neighbors(node_id, rel="FIXED_BY", depth=1)
        return fixes[0].summary if fixes else None

    def format_context_for_spec(
        self,
        spec_text: str = "",
        port_names: Optional[Iterable[str]] = None,
        verilator_codes: Optional[Sequence[str]] = None,
        *,
        max_chars: int = 520,
    ) -> str:
        """Build a compact GraphRAG prompt block for small local LLMs."""
        lines: List[str] = []
        protos = self.lookup_protocol(spec_text, port_names)
        for pid in protos[:2]:
            pnode = self._nodes[pid]
            parts: List[str] = [f"{pnode.label}:"]
            tpls = [n.label for n in self.neighbors(pid, rel="USES_TEMPLATE")]
            if tpls:
                parts.append(f"template={','.join(tpls[:2])}")
            subs = [n.label for n in self.neighbors(pid, rel="DECOMPOSES_INTO")]
            if subs:
                parts.append(f"blocks={','.join(subs[:4])}")
            invs = [n.summary for n in self.neighbors(pid, rel="HAS_INVARIANT")]
            if invs:
                parts.append(f"rule={invs[0]}")
            lines.append(" ".join(parts))

        for code in (verilator_codes or ()):
            fix = self.lookup_verilator_fix(code)
            if fix:
                lines.append(f"Fix {code}: {fix}")

        out = "\n".join(lines).strip()
        if len(out) > max_chars:
            return out[: max_chars - 3].rstrip() + "..."
        return out


def build_default_graph() -> KnowledgeGraph:
    """Populate the built-in ChipSutra VLSI/EDA knowledge graph."""
    g = KnowledgeGraph()

    # --- Protocols ---
    protocols = [
        ("proto:axi3", "AXI3", "AMBA AXI3 burst bus with WID and 4-bit AWLEN/ARLEN."),
        ("proto:axi4", "AXI4", "AMBA AXI4 burst bus with 8-bit AWLEN/ARLEN (no WID)."),
        ("proto:axi4_lite", "AXI4-Lite", "Single-beat register-mapped AXI-Lite bus."),
        ("proto:axis", "AXI-Stream", "Unidirectional ready/valid streaming bus."),
        ("proto:apb", "APB", "Low-power SETUP->ACCESS peripheral CSR bus."),
        ("proto:spi", "SPI", "Full-duplex synchronous serial master/slave bus."),
        ("proto:uart", "UART", "Asynchronous serial start/data/parity/stop frame."),
        ("proto:i2c", "I2C", "Open-drain 2-wire serial bus with START/STOP/ACK."),
        ("proto:fifo_sync", "Sync FIFO", "Single-clock circular buffer queue."),
        ("proto:cdc", "CDC", "Clock domain crossing with 2-FF or Gray-pointer sync."),
        ("proto:pcie", "PCIe", "High-speed serial link; use VIP for PHY/LTSSM."),
        ("proto:cxl", "CXL", "Cache-coherent interconnect over PCIe PHY."),
        ("proto:chi", "CHI/ACE", "Coherent mesh/bus protocol with snoops and credits."),
        ("proto:ddr", "DDR/LPDDR/HBM", "External memory controller/PHY protocol."),
    ]
    for nid, label, summary in protocols:
        g.add_node(nid, "protocol", label, summary)

    # --- Verified 0-token templates (match backend/rtlgen/templates.py IDs) ---
    for tpl_id in (
        "axi_lite_slave",
        "apb_slave",
        "axis_reg",
        "spi_master",
        "fifo_sync",
        "gray_counter",
        "regfile",
        "debouncer",
    ):
        g.add_node(f"tpl:{tpl_id}", "template", tpl_id, f"0-token Verilator-clean template `{tpl_id}`")

    # --- Decomposition sub-blocks ---
    for sb_id, label in (
        ("sub:clk_div", "clk_div"),
        ("sub:cdc_2ff", "cdc_2ff"),
        ("sub:shift_reg", "shift_reg"),
        ("sub:fsm_ctrl", "fsm_ctrl"),
        ("sub:aw_w_hs", "aw_w_handshake"),
        ("sub:ar_r_hs", "ar_r_handshake"),
        ("sub:csr_bank", "csr_bank"),
        ("sub:burst_cnt", "burst_counter"),
        ("sub:baud_gen", "baud_gen"),
        ("sub:gray_ptr", "gray_ptr_sync"),
    ):
        g.add_node(sb_id, "subblock", label, f"Reusable sub-block `{label}`")

    # --- Key protocol ports ---
    for port_id, label in (
        ("port:wid", "wid"),
        ("port:awlen4", "awlen[3:0]"),
        ("port:awlen8", "awlen[7:0]"),
        ("port:wstrb", "wstrb"),
        ("port:rlast", "rlast"),
        ("port:psel", "psel"),
        ("port:penable", "penable"),
        ("port:tvalid", "tvalid"),
        ("port:tready", "tready"),
        ("port:sclk", "sclk"),
    ):
        g.add_node(port_id, "port", label, f"Protocol signal `{label}`")

    # --- Formal SVA invariants ---
    invariants = [
        ("inv:valid_ready", "valid/ready stability", "(valid && !ready) |=> (valid && $stable(data))"),
        ("inv:axi_resp", "AXI OKAY/SLVERR", "bresp/rresp in {2'b00, 2'b10} and bvalid/rvalid held until ready"),
        ("inv:axi_rlast", "AXI RLAST", "rlast asserts only on final beat of AR burst"),
        ("inv:apb_phase", "APB SETUP->ACCESS", "penable only after psel; hold paddr/pwrite/pwdata until pready"),
        ("inv:fifo_excl", "FIFO full/empty", "!(full && empty) after reset; no write when full without pop"),
        ("inv:spi_cs", "SPI CS framing", "cs_n deasserts only in IDLE; sclk idle matches CPOL"),
        ("inv:cdc_sync", "CDC 2-FF sync", "never sample unsynchronized multi-bit bus across clocks"),
        ("inv:vip_scope", "VIP boundary", "use protocol VIP for burst/coherent/high-speed PHY timings"),
    ]
    for iid, label, summary in invariants:
        g.add_node(iid, "invariant", label, summary)

    # --- Verilator diagnostic codes -> fixes ---
    vfixes = [
        ("BLKANDNBLK", "Drive each register in ONE always_ff block using <= (never mix =, assign, or always_comb)."),
        ("MULTIDRIVEN", "Ensure every signal has a single driver across always_ff/always_comb/assign."),
        ("WIDTHTRUNC", "Use (W+1)-bit intermediates for arithmetic/overflow and explicit 1'b0/1'b1 flags."),
        ("WIDTHEXPAND", "Match RHS literal widths explicitly (e.g., W'd1 instead of unsized 1)."),
        ("LATCH", "Assign a default value to every output at the top of always_comb."),
        ("IMPLICIT", "Declare every internal signal explicitly with `logic <name>;` before use."),
        ("UNUSEDSIGNAL", "Remove dead signals or consume all bits explicitly (no phantom wires)."),
        ("UNDRIVEN", "Drive every declared output/signal in reset and active branches."),
        ("SYNCASYNCNET", "Use consistent sync or async reset style across the whole module."),
        ("CASEINCOMPLETE", "Add a `default:` branch to every case statement in always_comb."),
    ]
    for code, fix in vfixes:
        g.add_node(f"vcode:{code}", "verilator_code", code, f"Verilator diagnostic `{code}`")
        g.add_node(f"fix:{code}", "fix_pattern", f"fix_{code.lower()}", fix)
        g.add_edge(f"vcode:{code}", "FIXED_BY", f"fix:{code}")

    # --- Protocol edges ---
    edges: List[Tuple[str, str, str]] = [
        ("proto:axi3", "HAS_PORT", "port:wid"),
        ("proto:axi3", "HAS_PORT", "port:awlen4"),
        ("proto:axi3", "HAS_PORT", "port:rlast"),
        ("proto:axi3", "DECOMPOSES_INTO", "sub:aw_w_hs"),
        ("proto:axi3", "DECOMPOSES_INTO", "sub:ar_r_hs"),
        ("proto:axi3", "DECOMPOSES_INTO", "sub:burst_cnt"),
        ("proto:axi3", "HAS_INVARIANT", "inv:axi_rlast"),
        ("proto:axi3", "HAS_INVARIANT", "inv:vip_scope"),
        ("proto:axi4", "HAS_PORT", "port:awlen8"),
        ("proto:axi4", "HAS_PORT", "port:rlast"),
        ("proto:axi4", "DECOMPOSES_INTO", "sub:aw_w_hs"),
        ("proto:axi4", "DECOMPOSES_INTO", "sub:ar_r_hs"),
        ("proto:axi4", "DECOMPOSES_INTO", "sub:burst_cnt"),
        ("proto:axi4", "HAS_INVARIANT", "inv:axi_rlast"),
        ("proto:axi4", "HAS_INVARIANT", "inv:vip_scope"),
        ("proto:axi4_lite", "USES_TEMPLATE", "tpl:axi_lite_slave"),
        ("proto:axi4_lite", "HAS_PORT", "port:wstrb"),
        ("proto:axi4_lite", "DECOMPOSES_INTO", "sub:aw_w_hs"),
        ("proto:axi4_lite", "DECOMPOSES_INTO", "sub:ar_r_hs"),
        ("proto:axi4_lite", "DECOMPOSES_INTO", "sub:csr_bank"),
        ("proto:axi4_lite", "HAS_INVARIANT", "inv:axi_resp"),
        ("proto:axis", "USES_TEMPLATE", "tpl:axis_reg"),
        ("proto:axis", "HAS_PORT", "port:tvalid"),
        ("proto:axis", "HAS_PORT", "port:tready"),
        ("proto:axis", "HAS_INVARIANT", "inv:valid_ready"),
        ("proto:apb", "USES_TEMPLATE", "tpl:apb_slave"),
        ("proto:apb", "HAS_PORT", "port:psel"),
        ("proto:apb", "HAS_PORT", "port:penable"),
        ("proto:apb", "DECOMPOSES_INTO", "sub:csr_bank"),
        ("proto:apb", "HAS_INVARIANT", "inv:apb_phase"),
        ("proto:spi", "USES_TEMPLATE", "tpl:spi_master"),
        ("proto:spi", "HAS_PORT", "port:sclk"),
        ("proto:spi", "DECOMPOSES_INTO", "sub:clk_div"),
        ("proto:spi", "DECOMPOSES_INTO", "sub:cdc_2ff"),
        ("proto:spi", "DECOMPOSES_INTO", "sub:shift_reg"),
        ("proto:spi", "DECOMPOSES_INTO", "sub:fsm_ctrl"),
        ("proto:spi", "HAS_INVARIANT", "inv:spi_cs"),
        ("proto:uart", "DECOMPOSES_INTO", "sub:baud_gen"),
        ("proto:uart", "DECOMPOSES_INTO", "sub:shift_reg"),
        ("proto:uart", "DECOMPOSES_INTO", "sub:fsm_ctrl"),
        ("proto:i2c", "DECOMPOSES_INTO", "sub:clk_div"),
        ("proto:i2c", "DECOMPOSES_INTO", "sub:fsm_ctrl"),
        ("proto:fifo_sync", "USES_TEMPLATE", "tpl:fifo_sync"),
        ("proto:fifo_sync", "HAS_INVARIANT", "inv:fifo_excl"),
        ("proto:cdc", "USES_TEMPLATE", "tpl:gray_counter"),
        ("proto:cdc", "DECOMPOSES_INTO", "sub:cdc_2ff"),
        ("proto:cdc", "DECOMPOSES_INTO", "sub:gray_ptr"),
        ("proto:cdc", "HAS_INVARIANT", "inv:cdc_sync"),
        ("proto:pcie", "HAS_INVARIANT", "inv:vip_scope"),
        ("proto:cxl", "HAS_INVARIANT", "inv:vip_scope"),
        ("proto:chi", "HAS_INVARIANT", "inv:vip_scope"),
        ("proto:ddr", "HAS_INVARIANT", "inv:vip_scope"),
    ]
    for src, rel, dst in edges:
        g.add_edge(src, rel, dst)

    return g


@lru_cache(maxsize=1)
def get_default_graph() -> KnowledgeGraph:
    return build_default_graph()
