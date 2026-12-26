"""Hardware Specification Intermediate Representation (HSIR) & taxonomy classifier.

Unifies ChipSutra's existing spec extraction (`Contract`, `Spec-KG`, `invariants`,
`complexity router`, and `decomposition planner`) into one machine-readable JSON
contract that explicitly separates:
  - What the specification STATES (ports, clocks, resets, requirements, FSMs)
  - What the specification MISSES or CONFLICTS ON (`unresolved_items`, `spec_gaps`)

Taxonomy follows the 20 ASIC design families (D01-D20), 24 specification classes
(S01-S24), and L0-L7 hierarchy levels. Pure stdlib; never fabricates requirements.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from dv.contract import contract_from_spec
from dv.contract.schema import Contract
from rtlgen.decompose import plan_decomposition
from rtlgen.router import score_spec_complexity
from tb_spec_fill import detect_spec_invariants

# (id, family_label, priority, regex) — ordered most-specific first
_DESIGN_FAMILIES: List[Tuple[str, str, str, re.Pattern[str]]] = [
    ("D20", "Chiplet and Multi-Die", "P2", re.compile(r"\b(?:chiplet|die[- ]to[- ]die|d2d|ucie|inter[- ]die)\b", re.I)),
    ("D15", "AI/ML Accelerators", "P1", re.compile(r"\b(?:systolic|tensor|vector\s+processor|npu|mac\s+array)\b", re.I)),
    ("D17", "Security Hardware", "P1", re.compile(r"\b(?:aes|sha\d*|secure\s+boot|key\s+manager|cipher|hmac)\b", re.I)),
    ("D19", "Safety and Reliability", "P1", re.compile(r"\b(?:ecc|hamming|crc|parity|lockstep|fault\s+monitor)\b", re.I)),
    ("D18", "Low-Power Architecture", "P1", re.compile(r"\b(?:power\s+controller|retention|isolation\s+cell|upf|pg)\b", re.I)),
    ("D16", "High-Speed Interfaces", "P1", re.compile(r"\b(?:pcie|ethernet|usb\d*|ddr\d*|serdes)\b", re.I)),
    ("D14", "DSP Architecture", "P1", re.compile(r"\b(?:fir|iir|fft|filter|dsp)\b", re.I)),
    ("D13", "Interconnect and NoC", "P1", re.compile(r"\b(?:noc|crossbar|packet\s+switch|router)\b", re.I)),
    ("D12", "Cache and Coherency", "P1", re.compile(r"\b(?:cache|snoop|coherenc|tag\s+ram)\b", re.I)),
    ("D11", "Processor Architecture", "P1", re.compile(r"\b(?:risc-?v|rv32|rv64|cpu|pipeline(?!\s+reg(?:ister)?\b)|alu.*csr|branch\s+predict)\b", re.I)),
    ("D08", "DMA and Data Movement", "P0", re.compile(r"\b(?:dma|scatter[- ]gather|descriptor\s+engine)\b", re.I)),
    ("D06", "Bus Protocols", "P0", re.compile(r"\b(?:axi\d*[-_ ]?lite|axi\d*|ahb|apb|tilelink|wishbone)\b", re.I)),
    ("D07", "Peripheral Controllers", "P0", re.compile(r"\b(?:uart|spi|i2c|i3c|gpio|pwm|watchdog)\b", re.I)),
    ("D10", "Interrupt and Event Control", "P0", re.compile(r"\b(?:interrupt|irq|plic|clic|event\s+router)\b", re.I)),
    ("D05", "Memory Architecture", "P0", re.compile(r"(?<![A-Za-z0-9])fifo(?![A-Za-z0-9])|\bsram\b|\bregister\s+file\b|\bregfile\b", re.I)),
    ("D03", "Control Logic", "P0", re.compile(r"\b(?:arbiter|arbitration|scheduler|sequencer|fsm|state\s+machine)\b", re.I)),
    ("D04", "Data Path", "P0", re.compile(r"(?<![A-Za-z0-9])(?:alu|sat_add|adder|multiplier|divider|mac|accumulat)(?![A-Za-z0-9])", re.I)),
    ("D09", "Clock and Reset", "P0", re.compile(r"\b(?:clk_div|clock\s+div(?:ider)?|clock\s+gat|reset\s+controller|cdc(?:_sync)?|clock[- ]domain\s+cross)\b", re.I)),
    ("D02", "Sequential Logic", "P0", re.compile(r"(?<![A-Za-z0-9])(?:counter|cnt\d+|shift[-_ ]?reg|timer|edge[-_ ]?det(?:ector)?|debounc(?:er|e|ing)?|register)(?![A-Za-z0-9])|\bedge\s+detector\b", re.I)),
    ("D01", "Basic Digital Logic", "P0", re.compile(r"(?<![A-Za-z0-9])(?:mux\d*|multiplexer|decoder|encoder|comparator)(?![A-Za-z0-9])", re.I)),
]

_SPEC_CLASS_PATTERNS: List[Tuple[str, str, re.Pattern[str]]] = [
    ("S01", "Product Requirements", re.compile(r"\b(?:overview|scope|target\s+use|features?)\b", re.I)),
    ("S02", "System Architecture", re.compile(r"\b(?:system\s+architecture|subsystem|topology)\b", re.I)),
    ("S03", "Microarchitecture", re.compile(r"\b(?:microarchitecture|internal\s+architecture|datapath|pipeline)\b", re.I)),
    ("S04", "Functional", re.compile(r"\b(?:functional|behavior|behaviour|operation)\b", re.I)),
    ("S05", "Interface", re.compile(r"\b(?:interface|port\s+list|signal\s+direction|handshake)\b", re.I)),
    ("S06", "Protocol", re.compile(r"\b(?:protocol|cpol|cpha|baud|burst|valid/ready)\b", re.I)),
    ("S07", "Register", re.compile(r"\b(?:csr|register\s+map|bit\s*field|reset\s+value)\b", re.I)),
    ("S08", "Memory Map", re.compile(r"\b(?:memory\s+map|address\s+decod|base\s+address)\b", re.I)),
    ("S09", "Timing", re.compile(r"\b(?:timing|latency|throughput|setup|hold|mhz|ghz)\b", re.I)),
    ("S10", "Clock", re.compile(r"\b(?:clock|clk|posedge|clock\s+domain|cdc)\b", re.I)),
    ("S11", "Reset", re.compile(r"\b(?:reset|rst_n|active[- ]low|active[- ]high)\b", re.I)),
    ("S12", "Power", re.compile(r"\b(?:power\s+domain|retention|isolation|low[- ]power|upf)\b", re.I)),
    ("S13", "FSM", re.compile(r"\b(?:fsm|state\s+machine|idle|transition)\b", re.I)),
    ("S14", "Datapath", re.compile(r"\b(?:arithmetic|saturat|overflow|wraparound|signed|unsigned)\b", re.I)),
    ("S15", "Arbitration", re.compile(r"\b(?:arbiter|round[- ]robin|fixed\s+priority|fairness|starvation)\b", re.I)),
    ("S16", "Buffering", re.compile(r"\b(?:fifo|depth|backpressure|full|empty)\b", re.I)),
    ("S17", "Interrupt", re.compile(r"\b(?:interrupt|irq|masking|pending)\b", re.I)),
    ("S18", "Error Handling", re.compile(r"\b(?:error|recovery|overflow|underflow|timeout)\b", re.I)),
    ("S19", "Security", re.compile(r"\b(?:security|key|access\s+control|encrypt)\b", re.I)),
    ("S20", "Safety", re.compile(r"\b(?:safety|redundancy|fault|ecc|parity)\b", re.I)),
    ("S21", "Performance", re.compile(r"\b(?:bandwidth|ppa|area\s+budget|toggle[- ]rate)\b", re.I)),
    ("S22", "DFT", re.compile(r"\b(?:dft|scan|mbist|jtag|test\s+mode)\b", re.I)),
    ("S23", "Integration", re.compile(r"\b(?:integration|hierarchy|connectivity|wrapper)\b", re.I)),
    ("S24", "Verification", re.compile(r"\b(?:verification|testbench|directed\s+test|sva|assertion|coverage)\b", re.I)),
]

_HIERARCHY_BY_FAMILY = {
    "D01": ("L0", "Primitive"),
    "D02": ("L1", "Block"),
    "D03": ("L1", "Block"),
    "D04": ("L1", "Block"),
    "D05": ("L1", "Block"),
    "D06": ("L2", "IP"),
    "D07": ("L2", "IP"),
    "D08": ("L2", "IP"),
    "D09": ("L7", "Clock/Reset/Power"),
    "D10": ("L2", "IP"),
    "D11": ("L4", "SoC"),
    "D12": ("L3", "Subsystem"),
    "D13": ("L3", "Subsystem"),
    "D14": ("L2", "IP"),
    "D15": ("L3", "Subsystem"),
    "D16": ("L2", "IP"),
    "D17": ("L2", "IP"),
    "D18": ("L7", "Clock/Reset/Power"),
    "D19": ("L2", "IP"),
    "D20": ("L6", "Interchiplet"),
}


def classify_design_family(text: str, protocol: str = "") -> Dict[str, str]:
    blob = f"{protocol or ''}\n{text or ''}"
    for fid, label, prio, pat in _DESIGN_FAMILIES:
        if pat.search(blob):
            return {"id": fid, "label": label, "priority": prio}
    return {"id": "D00", "label": "Unclassified Digital Design", "priority": "P1"}


def classify_hierarchy_level(family_id: str) -> Dict[str, str]:
    lid, label = _HIERARCHY_BY_FAMILY.get(family_id, ("L1", "Block"))
    return {"id": lid, "label": label}


def detect_spec_classes(text: str) -> List[Dict[str, str]]:
    found: List[Dict[str, str]] = []
    for sid, label, pat in _SPEC_CLASS_PATTERNS:
        if pat.search(text or ""):
            found.append({"id": sid, "label": label})
    return found


def detect_spec_gaps(family_id: str, text: str, spec: Contract) -> List[Dict[str, str]]:
    """Identify domain-specific missing requirements WITHOUT inventing answers."""
    low = (text or "").lower()
    gaps: List[Dict[str, str]] = []

    def add(gid: str, topic: str, question: str) -> None:
        gaps.append({"id": gid, "topic": topic, "question": question, "blocking": "false"})

    if family_id == "D05" and "fifo" in low:
        if "overflow" not in low:
            add("GAP-FIFO-OVF", "overflow", "Overflow behavior (drop write vs error flag) is not specified.")
        if "underflow" not in low:
            add("GAP-FIFO-UDF", "underflow", "Underflow behavior when reading an empty FIFO is not specified.")
        if "simultaneous" not in low and "concurrent" not in low:
            add("GAP-FIFO-SIMUL", "simultaneous_rw", "Simultaneous read/write behavior at full/empty boundaries needs clarification.")
        if "latency" not in low and "fwft" not in low and "fall-through" not in low:
            add("GAP-FIFO-LAT", "read_latency", "Read latency (0-cycle FWFT vs 1-cycle registered dout) is not specified.")
    elif family_id == "D07" and "spi" in low:
        if "msb" not in low and "lsb" not in low:
            add("GAP-SPI-ORDER", "bit_order", "Serial bit order (MSB-first vs LSB-first) is not specified.")
        if "cpol" not in low or "cpha" not in low:
            add("GAP-SPI-MODE", "spi_mode", "CPOL/CPHA mode(s) are not explicitly specified.")
    elif family_id == "D02" and ("counter" in low or "cnt" in (spec.design.name or "").lower()):
        if "wrap" not in low and "saturat" not in low and "clamp" not in low:
            add("GAP-CNT-OVF", "rollover", "Overflow behavior (wraparound vs saturate) is not specified.")

    return gaps


@dataclass
class HSIR:
    """Machine-readable Hardware Specification Intermediate Representation."""

    design_id: str
    design_family: Dict[str, str]
    hierarchy_level: Dict[str, str]
    protocol: str
    spec_classes: List[Dict[str, str]]
    parameters: List[str]
    ports: List[Dict[str, Any]]
    clocks: List[Dict[str, Any]]
    resets: List[Dict[str, Any]]
    state_machines: List[Dict[str, Any]]
    timing: Dict[str, Any]
    invariants: List[Dict[str, Any]]
    requirement_links: List[Dict[str, Any]]
    unresolved_items: List[Dict[str, Any]]
    spec_gaps: List[Dict[str, str]]
    decomp_plan: Dict[str, Any] = field(default_factory=dict)
    routing: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "hsir_version": "0.1",
            "design_id": self.design_id,
            "design_family": self.design_family,
            "hierarchy_level": self.hierarchy_level,
            "protocol": self.protocol,
            "spec_classes": self.spec_classes,
            "parameters": self.parameters,
            "ports": self.ports,
            "clocks": self.clocks,
            "resets": self.resets,
            "state_machines": self.state_machines,
            "timing": self.timing,
            "invariants": self.invariants,
            "requirement_links": self.requirement_links,
            "unresolved_items": self.unresolved_items,
            "spec_gaps": self.spec_gaps,
            "decomp_plan": self.decomp_plan,
            "routing": self.routing,
        }


def assign_quality_tier(result: Dict[str, Any]) -> Dict[str, Any]:
    """Assign a learning-data quality tier (Q0-Q5) from objective tool evidence.

    Never assigns Q6 (expert-approved release artifact) automatically — that
    requires explicit human review.
    """
    if not result:
        return {"tier": "Q0", "reason": "no_evidence"}
    verdict = str(result.get("verdict") or "")
    rtl_sum = result.get("rtl_summary") or {}
    rtl_label = str(rtl_sum.get("label") or "")
    sim = result.get("sim") or {}
    mut = result.get("mutation") or {}
    formal = result.get("formal") or {}
    hsir = result.get("hsir") or {}

    if verdict == "verified_oss":
        mut_ok = (mut.get("total") or 0) >= 1 and (mut.get("kill_rate") or 0.0) >= 1.0
        formal_ok = str(formal.get("status") or "").lower() in ("pass", "proven")
        if mut_ok and formal_ok:
            return {"tier": "Q5", "reason": "verified_oss+mutation_100pct+formal_pass"}
        return {"tier": "Q4", "reason": "verified_oss+independent_tests"}
    if sim.get("ok") or rtl_label in ("lint_clean", "synth_clean", "pass"):
        return {"tier": "Q3", "reason": f"rtl_gate:{rtl_label or 'sim_ok'}"}
    if hsir.get("ports"):
        return {"tier": "Q1", "reason": "schema_valid_hsir"}
    return {"tier": "Q0", "reason": "raw_unverified"}


def build_execution_manifest(
    result: Dict[str, Any],
    *,
    model_id: str = "",
    toolchain: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Immutable execution manifest for reproducibility and continual learning."""
    hsir = result.get("hsir") or {}
    q = assign_quality_tier(result)
    return {
        "hsir_version": hsir.get("hsir_version", "0.1"),
        "design_id": hsir.get("design_id", "dut"),
        "design_family": (hsir.get("design_family") or {}).get("id", "D00"),
        "hierarchy_level": (hsir.get("hierarchy_level") or {}).get("id", "L1"),
        "rtl_engine": result.get("rtl_engine") or "",
        "rtl_template": result.get("rtl_template"),
        "escalation_reason": result.get("escalation_reason"),
        "model_id": model_id,
        "verdict": result.get("verdict") or "unproven",
        "is_tool_of_record": False,
        "oracle_isolated": bool(result.get("oracle_isolated", True)),
        "quality_tier": q["tier"],
        "quality_reason": q["reason"],
        "toolchain": dict(toolchain or {}),
    }


def hsir_prompt_block(hsir: Dict[str, Any], *, max_chars: int = 1200) -> str:
    """Compact HSIR summary block for spec2rtl / spec2tb LLM prompts."""
    if not hsir:
        return ""
    fam = hsir.get("design_family") or {}
    hier = hsir.get("hierarchy_level") or {}
    lines = [
        f"--- HSIR v{hsir.get('hsir_version', '0.1')} ---",
        f"design={hsir.get('design_id', 'dut')} family={fam.get('id', 'D00')} ({fam.get('label', '')}) level={hier.get('id', 'L1')} protocol={hsir.get('protocol', 'generic')}",
    ]
    ports = hsir.get("ports") or []
    if ports:
        lines.append("ports: " + ", ".join(f"{p['direction']} {p.get('width') or ''}{p['name']}".replace("  ", " ") for p in ports[:16]))
    clks = hsir.get("clocks") or []
    if clks:
        lines.append("clocks: " + ", ".join(c["name"] + (f"@{c['freq_hz']}Hz" if c.get("freq_hz") else "") for c in clks))
    rsts = hsir.get("resets") or []
    if rsts:
        lines.append("resets: " + ", ".join(f"{r['name']}({r.get('active') or '?'},{r.get('style') or '?'})" for r in rsts))
    for fsm in hsir.get("state_machines") or []:
        if fsm.get("states"):
            lines.append(f"fsm({fsm['sub_block']}): " + " -> ".join(fsm["states"]))
    unresolved = hsir.get("unresolved_items") or []
    if unresolved:
        lines.append("UNRESOLVED: " + "; ".join(f"{u['id']}: {u['question']}" for u in unresolved[:4]))
    gaps = hsir.get("spec_gaps") or []
    if gaps:
        lines.append("SPEC_GAPS (do NOT invent silently): " + "; ".join(g["id"] for g in gaps[:5]))
    out = "\n".join(lines)
    return out[:max_chars]


def validate_hsir(hsir: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic pre-generation HSIR validation (never calls an LLM)."""
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []
    if not hsir:
        return {"ok": False, "errors": [{"code": "empty_hsir", "detail": "HSIR is empty"}], "warnings": []}

    seen_ports = set()
    for p in hsir.get("ports") or []:
        name = str(p.get("name") or "").strip()
        direction = str(p.get("direction") or "").lower()
        bits = p.get("bits")
        if not name:
            errors.append({"code": "missing_port_name", "detail": "Port entry is missing a name."})
            continue
        low = name.lower()
        if low in seen_ports:
            errors.append({"code": "duplicate_port", "detail": f"Duplicate port `{name}`."})
        seen_ports.add(low)
        if direction not in ("input", "output", "inout"):
            errors.append({"code": "invalid_direction", "detail": f"Port `{name}` has invalid direction `{direction}`."})
        if isinstance(bits, int) and bits < 1:
            errors.append({"code": "invalid_width", "detail": f"Port `{name}` has invalid bit width `{bits}`."})

    for r in hsir.get("resets") or []:
        if str(r.get("style") or "").lower() == "mixed":
            warnings.append({
                "code": "mixed_reset",
                "detail": f"Reset `{r.get('name')}` is described as both sync and async.",
            })

    for u in hsir.get("unresolved_items") or []:
        if u.get("blocking"):
            warnings.append({
                "code": "blocking_ambiguity",
                "detail": f"{u.get('id')}: {u.get('question')}",
            })

    for g in hsir.get("spec_gaps") or []:
        warnings.append({"code": "spec_gap", "detail": f"{g.get('id')}: {g.get('question')}"})

    return {"ok": not errors, "errors": errors, "warnings": warnings}


def build_hsir(spec_text: str, *, contract: Optional[Contract] = None) -> HSIR:
    """Build a structured HSIR object from any natural-language hardware spec."""
    spec = contract or contract_from_spec(spec_text or "")
    top = spec.design.name or "dut"
    fam = classify_design_family(f"{top}\n{spec_text or ''}", spec.design.protocol or "")
    hier = classify_hierarchy_level(fam["id"])
    spec_classes = detect_spec_classes(spec_text or "")
    plan = plan_decomposition(spec, spec_text or "")
    route = score_spec_complexity(spec, spec_text or "")

    mod = {
        "name": top,
        "ports": [
            {"name": p.name, "direction": p.direction, "width": p.width or ""}
            for p in spec.ports
        ],
    }
    reqs = [{"id": r.id, "kind": r.kind, "text": r.text} for r in spec.requirements]
    invs = detect_spec_invariants(mod, reqs)

    fsms = [
        {"sub_block": b.name, "states": list(b.states)}
        for b in plan.sub_blocks
        if b.id == "fsm_ctrl"
    ]
    unresolved = [
        {
            "id": a.id,
            "blocking": a.blocking,
            "question": a.question,
            "default": a.default,
        }
        for a in spec.ambiguities
    ]
    gaps = detect_spec_gaps(fam["id"], spec_text or "", spec)

    return HSIR(
        design_id=top,
        design_family=fam,
        hierarchy_level=hier,
        protocol=spec.design.protocol or "generic",
        spec_classes=spec_classes,
        parameters=sorted({a.question.split("=")[-1].strip(" .") for a in spec.ambiguities if "Symbolic port width" in a.question}),
        ports=[
            {"name": p.name, "direction": p.direction, "width": p.width or "", "bits": p.bits, "role": p.role}
            for p in spec.ports
        ],
        clocks=[{"name": cl.name, "freq_hz": cl.freq_hz, "src": cl.src} for cl in spec.clocks],
        resets=[{"name": r.name, "active": r.active, "style": r.style, "src": r.src} for r in spec.resets],
        state_machines=fsms,
        timing={
            "clk_hz": spec.timing.clk_hz,
            "baud": spec.timing.baud,
            "clks_per_bit": spec.timing.clks_per_bit,
            "note": spec.timing.note,
        },
        invariants=invs,
        requirement_links=reqs,
        unresolved_items=unresolved,
        spec_gaps=gaps,
        decomp_plan=plan.to_dict(),
        routing=route.to_dict(),
    )
