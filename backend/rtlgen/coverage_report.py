"""Requirement traceability coverage report and Verilator failure-fingerprint classifier.

Patterns borrowed from `mini-spec2rtl-agent` (`final_report.md` + `reflection.json`)
and `DENSLIN/SpecToRTL` (bounded compiler-in-the-loop self-repair hints).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from rtlgen.spec_ir import SpecIR

CoverageStatus = Literal["implemented_det", "implemented_llm", "unimplemented", "skipped_analog"]


class CoverageItem(BaseModel):
    item_id: str
    category: str  # port | register | command | fsm | datapath | behavioral_rule | timing
    name: str
    status: CoverageStatus
    owning_module: str = ""
    verified_by: List[str] = Field(default_factory=list)


class SpecCoverageReport(BaseModel):
    module_name: str
    digital_total: int = 0
    covered: int = 0
    coverage_pct: float = 0.0
    unimplemented_count: int = 0
    unmapped_sections: List[str] = Field(default_factory=list)
    items: List[CoverageItem] = Field(default_factory=list)

    def to_markdown(self) -> str:
        lines = [
            f"# Coverage Report — `{self.module_name}`",
            "",
            f"- **Digital requirements covered:** {self.covered} / {self.digital_total} ({self.coverage_pct:.1f}%)",
            f"- **Unimplemented items:** {self.unimplemented_count}",
            f"- **Unmapped spec sections:** {len(self.unmapped_sections)}",
            "",
            "| ID | Category | Name | Status | Owner | Verified By |",
            "|---|---|---|---|---|---|",
        ]
        for it in self.items:
            ver = ", ".join(it.verified_by) if it.verified_by else "-"
            lines.append(f"| `{it.item_id}` | {it.category} | `{it.name}` | `{it.status}` | `{it.owning_module or '-'}` | {ver} |")
        if self.unmapped_sections:
            lines.extend(["", "## Unmapped Sections"])
            for sec in self.unmapped_sections:
                lines.append(f"- {sec}")
        return "\n".join(lines) + "\n"


def build_coverage_report(
    ir: SpecIR,
    *,
    graph_report: Optional[Dict[str, Any]] = None,
    lint_ok: bool = False,
    sim_ok: bool = False,
) -> SpecCoverageReport:
    """Compute traceability coverage across every item in `SpecIR`."""
    claimed = set((graph_report or {}).get("claimed_kinds") or [])
    det_leaves = list((graph_report or {}).get("deterministic_leaves") or [])
    ver_tags: List[str] = []
    if lint_ok:
        ver_tags.append("verilator_lint")
    if sim_ok:
        ver_tags.append("verilator_sim")

    items: List[CoverageItem] = []

    def _owner(kind_hint: str) -> str:
        for lf in det_leaves:
            if kind_hint in lf:
                return lf
        return ir.module_name

    for idx, p in enumerate(ir.ports, start=1):
        status: CoverageStatus = "implemented_llm" if p.source == "llm_gap_fill" else "implemented_det"
        items.append(CoverageItem(item_id=f"PORT-{idx:02d}", category="port", name=p.name, status=status, owning_module=ir.module_name, verified_by=list(ver_tags)))

    for idx, r in enumerate(ir.registers, start=1):
        st: CoverageStatus = "implemented_det" if ("registers" in claimed or not graph_report) else "unimplemented"
        items.append(CoverageItem(item_id=f"REG-{idx:02d}", category="register", name=r.name, status=st, owning_module=_owner("csr"), verified_by=list(ver_tags) if st != "unimplemented" else []))

    for idx, c in enumerate(ir.commands, start=1):
        st = "implemented_det" if ("spi_slave_cmd" in claimed or not graph_report) else "unimplemented"
        items.append(CoverageItem(item_id=f"CMD-{idx:02d}", category="command", name=c.name, status=st, owning_module=_owner("spi_slave"), verified_by=list(ver_tags) if st != "unimplemented" else []))

    for idx, fs in enumerate(ir.fsms, start=1):
        st = "implemented_det" if ("fsm" in claimed or not graph_report) else "unimplemented"
        items.append(CoverageItem(item_id=f"FSM-{idx:02d}", category="fsm", name=fs.name, status=st, owning_module=_owner(fs.name), verified_by=list(ver_tags) if st != "unimplemented" else []))

    for idx, dp in enumerate(ir.datapaths, start=1):
        st = "implemented_det" if (dp.kind in claimed or dp.name in claimed or any(dp.kind in lf for lf in det_leaves) or not graph_report) else "unimplemented"
        items.append(CoverageItem(item_id=f"DP-{idx:02d}", category="datapath", name=f"{dp.name} ({dp.kind})", status=st, owning_module=_owner(dp.name), verified_by=list(ver_tags) if st != "unimplemented" else []))

    has_spi = "spi_slave_cmd" in claimed
    for br in ir.behavioral_rules:
        if br.source == "llm_gap_fill":
            st = "implemented_llm"
        elif has_spi and any(k in br.action.lower() for k in ("slave", "csb", "reload", "load operation")):
            st = "implemented_det"
        else:
            st = "unimplemented"
        items.append(
            CoverageItem(
                item_id=br.id,
                category="behavioral_rule",
                name=br.action[:60],
                status=st,
                owning_module=ir.module_name if st != "unimplemented" else "",
                verified_by=list(ver_tags) if st != "unimplemented" else [],
            )
        )

    for idx, tc in enumerate(ir.timing_constraints, start=1):
        items.append(
            CoverageItem(
                item_id=f"TIM-{idx:02d}",
                category="timing",
                name=f"{tc.symbol}={tc.value:g}{tc.unit}",
                status="skipped_analog" if tc.unit.lower() in ("ma", "ua", "pa", "v", "pf", "nf") else "implemented_det",
                owning_module=ir.module_name,
                verified_by=["spec_header"] if tc.unit.lower() not in ("ma", "ua", "pa", "v", "pf", "nf") else [],
            )
        )

    digital = [it for it in items if it.status != "skipped_analog"]
    covered = [it for it in digital if it.status in ("implemented_det", "implemented_llm")]
    unimp = [it for it in digital if it.status == "unimplemented"]
    pct = (100.0 * len(covered) / len(digital)) if digital else 0.0

    return SpecCoverageReport(
        module_name=ir.module_name,
        digital_total=len(digital),
        covered=len(covered),
        coverage_pct=pct,
        unimplemented_count=len(unimp),
        unmapped_sections=[u.title for u in ir.unmapped_items],
        items=items,
    )


_FINGERPRINT_RULES = [
    ("width_mismatch", re.compile(r"WIDTHEXPAND|WIDTHTRUNC|WIDTHCONCAT|Operator .* expects \d+ bits", re.I), "Match operand and LHS bit widths explicitly with sized literals (e.g., 8'd0) or explicit slice/zero-extension."),
    ("unused_signal", re.compile(r"UNUSEDSIGNAL|UNUSEDPARAM", re.I), "Remove dead signals/parameters or shrink shift registers to only the bits actually read."),
    ("latch", re.compile(r"LATCH|inferred latch", re.I), "Assign default values to all combinational outputs at the top of `always_comb` or add an `else`/`default` branch."),
    ("port_mismatch", re.compile(r"PINMISSING|PINNOTFOUND|PINCONNECTEMPTY|Cannot find port", re.I), "Align instantiation port names and connections exactly with the module declaration."),
    ("decl_filename", re.compile(r"DECLFILENAME", re.I), "Put each module in a `.sv` file matching its module name."),
    ("assertion_fail", re.compile(r"Assertion failed|FAIL\s+", re.I), "Inspect the failing signal trace/edge condition and verify reset, CDC edge polarity, and bit ordering."),
    ("sim_timeout", re.compile(r"timeout|timed out", re.I), "Check clock/reset toggling in the testbench and ensure `$finish` is reachable."),
    ("syntax", re.compile(r"syntax error|unexpected", re.I), "Fix SystemVerilog syntax near the reported line (missing semicolon, `end`, `begin`, or comma)."),
]


def classify_verilator_failure(log_text: str) -> Dict[str, Any]:
    """Classify Verilator lint/sim output into a structured repair fingerprint."""
    txt = log_text or ""
    first_line = next((ln.strip() for ln in txt.splitlines() if ln.strip()), "")
    for category, pat, hint in _FINGERPRINT_RULES:
        m = pat.search(txt)
        if m:
            matched_line = next((ln.strip() for ln in txt.splitlines() if pat.search(ln)), first_line)
            return {"category": category, "hint": hint, "line": matched_line[:240]}
    return {"category": "unknown", "hint": "Inspect the compiler/simulator error line and repair the offending module.", "line": first_line[:240]}
