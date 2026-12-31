"""Build ChipSutra DeepSeek-Coder-6.7B v3 dataset (lint-clean + sim-PASS gated, zero TB bleed).

Improvements over v2 (`build_ds6p7b_v2_dataset.py`):
  1. Hard filter stripping pure-SV class-TB bleed (`class `, `mailbox`,
     `virtual interface`, `randomize()`, `covergroup`, `uvm_`) from RTL rows.
  2. Real WSL Verilator `--lint-only -Wall` gate on every RTL row, plus real
     `--binary` simulation gate on every deterministic DG-2 leaf (RTL + TB).
  3. Adds DG-4 scoped `custom_op` synthesis examples generated directly via
     `DataflowGraph.build_custom_op_prompt()` so the model learns exact
     boundary-port compliance (`out_port`, clock, reset, zero extra ports).
  4. Adds narrow JSON graph-plan examples matching `spec_to_graph.augment_graph_with_custom_nodes()`.
  5. Writes `chipsutra_ds6p7b_v3_train.jsonl` + `chipsutra_ds6p7b_v3_meta.json`
     under `$CHIPSUTRA_OUT_DIR` or `~/Downloads`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from rtlgen.addr_decode_gen import AddressSlot, render_apb_addr_decode_rtl, render_apb_addr_decode_tb
from rtlgen.csr_gen import RegFieldSpec, RegisterSpec, render_apb_csr_rtl, render_apb_csr_tb
from rtlgen.datapath_graph import (
    DataflowGraph,
    _render_leaf_sv,
    build_counter_datapath_from_spec,
    render_leaf_tb,
)
from rtlgen.fsm_gen import FsmStateSpec, render_fsm_rtl, render_fsm_tb
from rtlgen.irq_ctrl_gen import IrqSourceSpec, render_irq_ctrl_rtl, render_irq_ctrl_tb

_OUT_DIR = Path(os.environ.get("CHIPSUTRA_OUT_DIR") or (Path.home() / "Downloads"))
OUT_JSONL = _OUT_DIR / "chipsutra_ds6p7b_v3_train.jsonl"
OUT_META = _OUT_DIR / "chipsutra_ds6p7b_v3_meta.json"

SYSTEM_RTL_V3 = (
    "You are ChipSutra-VLSI, a principal SystemVerilog RTL design engineer. "
    "Output ONLY clean, synthesizable IEEE 1800 SystemVerilog inside a single ```systemverilog block. "
    "Match every requested module name and port name/width EXACTLY. "
    "No testbenches, no classes/interfaces/mailboxes/covergroups/uvm_*, no TODOs, no trailing omissions. "
    "Use <= in always_ff and = in always_comb with top-of-block defaults."
)

SYSTEM_GRAPH_V3 = (
    "You are ChipSutra-VLSI architecture planner. "
    "Output ONLY a valid JSON object with keys `nodes` and `edges` inside a ```json block. "
    "Tag every node with accurate `width`, `clock`, and `reset`. "
    "Never omit cross-clock metadata."
)

_TB_BLEED_RE = re.compile(
    r"\b(class\s+\w+|endclass|mailbox|virtual\s+interface|randomize\s*\(|covergroup|uvm_\w+)\b"
)


def has_tb_bleed(sv: str) -> bool:
    return bool(_TB_BLEED_RE.search(sv or ""))


def _ensure_eof_nl(sv: str) -> str:
    s = (sv or "").strip()
    return f"{s}\n" if s else ""


def _wsl_path(win_path: Path) -> str:
    p = str(win_path.resolve()).replace("\\", "/")
    if len(p) >= 2 and p[1] == ":":
        return f"/mnt/{p[0].lower()}{p[2:]}"
    return p


def _verilator_lint(mod_name: str, sv: str, work_dir: Path) -> Tuple[bool, str]:
    sv_file = work_dir / f"{mod_name}.sv"
    sv_file.write_text(_ensure_eof_nl(sv), encoding="utf-8", newline="\n")
    r = subprocess.run(
        ["wsl", "verilator", "--lint-only", "-Wall", "--top-module", mod_name, _wsl_path(sv_file)],
        text=True,
        capture_output=True,
    )
    return r.returncode == 0, (r.stderr or "").strip()


def _verilator_sim(mod_name: str, dut_sv: str, tb_sv: str, work_dir: Path) -> Tuple[bool, str]:
    dut_file = work_dir / f"{mod_name}.sv"
    tb_file = work_dir / f"{mod_name}_tb.sv"
    obj_dir = work_dir / f"obj_{mod_name}"
    dut_file.write_text(_ensure_eof_nl(dut_sv), encoding="utf-8", newline="\n")
    tb_file.write_text(_ensure_eof_nl(tb_sv), encoding="utf-8", newline="\n")
    b = subprocess.run(
        [
            "wsl", "verilator", "--binary", "-Wno-fatal", "--timing",
            "--top-module", f"{mod_name}_tb",
            "-Mdir", _wsl_path(obj_dir),
            _wsl_path(dut_file), _wsl_path(tb_file),
        ],
        text=True,
        capture_output=True,
    )
    if b.returncode != 0:
        return False, f"build_fail: {(b.stderr or '')[:200]}"
    r = subprocess.run(["wsl", _wsl_path(obj_dir / f"V{mod_name}_tb")], text=True, capture_output=True)
    out = (r.stdout or "").strip()
    return (r.returncode == 0 and "PASS" in out), out[:200]


def _make_row(system: str, user: str, assistant: str, tag: str, *, sim_pass: bool = False, lint_ok: bool = True) -> Dict[str, Any]:
    return {
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
            {"role": "assistant", "content": assistant},
        ],
        "meta": {"tag": tag, "lint_ok": lint_ok, "sim_pass": sim_pass, "version": "v3"},
    }


def _build_dg2_leaf_rows(work_dir: Path) -> Tuple[List[Dict[str, Any]], Counter]:
    rows: List[Dict[str, Any]] = []
    stats: Counter = Counter()

    # Datapath leaves
    dp_specs = [
        ("fifo_sync", {"width": 8, "depth": 4}),
        ("fifo_sync", {"width": 16, "depth": 8}),
        ("fifo_async_gray", {"width": 8, "depth": 4}),
        ("skid_buf", {"width": 32}),
        ("skid_buf", {"width": 16}),
        ("shift_reg", {"width": 8, "direction": "left"}),
        ("shift_reg", {"width": 8, "direction": "right"}),
        ("lfsr", {"width": 8}),
        ("lfsr", {"width": 15}),
    ]
    g = DataflowGraph("v3_dp_seeds")
    for idx, (kind, attrs) in enumerate(dp_specs):
        nm = f"v3_{kind}_{idx}"
        n = g.add_node(nm, kind, **attrs)
        sv = _render_leaf_sv(n)
        tb = render_leaf_tb(n)
        if not sv or not tb or has_tb_bleed(sv):
            stats["rejected_bleed"] += 1
            continue
        lint_ok, lerr = _verilator_lint(nm, sv, work_dir)
        sim_ok, serr = _verilator_sim(nm, sv, tb, work_dir) if lint_ok else (False, lerr)
        if lint_ok and sim_ok:
            user = f"Synthesize ONE Verilator `-Wall` clean IEEE 1800 SystemVerilog `{kind}` module named `{nm}` with params {json.dumps(attrs)}."
            rows.append(_make_row(SYSTEM_RTL_V3, user, f"```systemverilog\n{_ensure_eof_nl(sv)}```", f"dg2_{kind}", sim_pass=True, lint_ok=True))
            stats["dg2_pass"] += 1
        else:
            stats["dg2_fail"] += 1
            print(f"SKIP {nm}: lint={lint_ok} sim={sim_ok} msg={serr[:120]}")

    # M1-M5 structured leaves
    regs = [
        RegisterSpec(offset=0x00, name="CTRL", access="RW", reset=0, fields=[
            RegFieldSpec(name="EN", msb=0, lsb=0, access="RW", reset=0),
            RegFieldSpec(name="START", msb=1, lsb=1, access="W1P", reset=0),
        ]),
        RegisterSpec(offset=0x04, name="STATUS", access="W1C", reset=0, fields=[
            RegFieldSpec(name="DONE", msb=0, lsb=0, access="W1C", reset=0),
        ]),
    ]
    m_cases = [
        ("v3_apb_csr_sb", "csr_bank", render_apb_csr_rtl("v3_apb_csr_sb", regs, sideband=True), render_apb_csr_tb("v3_apb_csr_sb", regs), "Write an APB3 CSR bank `v3_apb_csr_sb` with sideband ports (CTRL.EN RW, CTRL.START W1P, STATUS.DONE W1C)."),
        ("v3_apb_decode", "addr_decode", render_apb_addr_decode_rtl("v3_apb_decode", [AddressSlot(slot="s0", module="p0", base=0x0, end=0xFF), AddressSlot(slot="s1", module="p1", base=0x100, end=0x1FF)]), render_apb_addr_decode_tb("v3_apb_decode", [AddressSlot(slot="s0", module="p0", base=0x0, end=0xFF), AddressSlot(slot="s1", module="p1", base=0x100, end=0x1FF)]), "Write a 2-slot APB3 address decoder `v3_apb_decode` with unmapped slave error trap."),
        ("v3_irq_ctrl_8", "irq_ctrl", render_irq_ctrl_rtl("v3_irq_ctrl_8", 8, [IrqSourceSpec(bit=0, source="dma", event="DONE"), IrqSourceSpec(bit=1, source="spi", event="RX_VALID")]), render_irq_ctrl_tb("v3_irq_ctrl_8", 8, [IrqSourceSpec(bit=0, source="dma", event="DONE"), IrqSourceSpec(bit=1, source="spi", event="RX_VALID")]), "Write an 8-bit APB3 interrupt controller `v3_irq_ctrl_8` with W1C status, mask, and active IRQ outputs."),
        ("v3_fsm_3st", "fsm", render_fsm_rtl("v3_fsm_3st", [FsmStateSpec(name="ST_IDLE", transitions=["ST_RUN"]), FsmStateSpec(name="ST_RUN", transitions=["ST_DONE"]), FsmStateSpec(name="ST_DONE", transitions=["ST_IDLE"])]), render_fsm_tb("v3_fsm_3st", [FsmStateSpec(name="ST_IDLE", transitions=["ST_RUN"]), FsmStateSpec(name="ST_RUN", transitions=["ST_DONE"]), FsmStateSpec(name="ST_DONE", transitions=["ST_IDLE"])]), "Write a 3-state explicit-width enum FSM `v3_fsm_3st` (ST_IDLE -> ST_RUN -> ST_DONE -> ST_IDLE)."),
    ]
    for nm, tag, sv, tb, prompt in m_cases:
        if has_tb_bleed(sv):
            stats["rejected_bleed"] += 1
            continue
        lint_ok, lerr = _verilator_lint(nm, sv, work_dir)
        sim_ok, serr = _verilator_sim(nm, sv, tb, work_dir) if lint_ok else (False, lerr)
        if lint_ok and sim_ok:
            rows.append(_make_row(SYSTEM_RTL_V3, prompt, f"```systemverilog\n{_ensure_eof_nl(sv)}```", f"m1m5_{tag}", sim_pass=True, lint_ok=True))
            stats["m1m5_pass"] += 1
        else:
            stats["m1m5_fail"] += 1
            print(f"SKIP {nm}: lint={lint_ok} sim={sim_ok} msg={serr[:120]}")

    return rows, stats


def _build_dg4_custom_op_rows(work_dir: Path) -> Tuple[List[Dict[str, Any]], Counter]:
    rows: List[Dict[str, Any]] = []
    stats: Counter = Counter()

    ops = [
        (
            "rot1_op", 8, "REQ-042",
            "Register output y on posedge clk: if (!rst_n) y <= 8'd0; else y <= {x[6:0], x[7]};",
            "module rot1_op (\n  input  logic       clk,\n  input  logic       rst_n,\n  input  logic [7:0] x,\n  output logic [7:0] y\n);\n  always_ff @(posedge clk) begin\n    if (!rst_n) y <= 8'd0;\n    else y <= {x[6:0], x[7]};\n  end\nendmodule\n",
            "module rot1_op_tb;\n  logic clk=0, rst_n=0; logic [7:0] x=8'h81, y;\n  always #5 clk = ~clk;\n  rot1_op dut(.*);\n  initial begin repeat(2) @(posedge clk); @(negedge clk); rst_n=1; @(posedge clk); #1; if (y!==8'h03) $fatal(1,\"got=%02h\",y); $display(\"PASS rot1_op\"); $finish; end\nendmodule\n",
        ),
        (
            "sat_inc_op", 8, "REQ-051",
            "Saturating 8-bit increment registered on posedge clk: reset to 0, else saturate at 8'hFF (never wrap).",
            "module sat_inc_op (\n  input  logic       clk,\n  input  logic       rst_n,\n  input  logic [7:0] x,\n  output logic [7:0] y\n);\n  always_ff @(posedge clk) begin\n    if (!rst_n) y <= 8'd0;\n    else y <= (x == 8'hFF) ? 8'hFF : (x + 8'd1);\n  end\nendmodule\n",
            "module sat_inc_op_tb;\n  logic clk=0, rst_n=0; logic [7:0] x=8'hFE, y;\n  always #5 clk = ~clk;\n  sat_inc_op dut(.*);\n  initial begin repeat(2) @(posedge clk); @(negedge clk); rst_n=1; @(posedge clk); #1; if (y!==8'hFF) $fatal(1,\"fe\"); @(negedge clk); x=8'hFF; @(posedge clk); #1; if (y!==8'hFF) $fatal(1,\"ff\"); $display(\"PASS sat_inc_op\"); $finish; end\nendmodule\n",
        ),
        (
            "xor_mask_op", 8, "REQ-063",
            "Register output y on posedge clk as x XOR 8'hA5; synchronous active-low reset to 8'd0.",
            "module xor_mask_op (\n  input  logic       clk,\n  input  logic       rst_n,\n  input  logic [7:0] x,\n  output logic [7:0] y\n);\n  always_ff @(posedge clk) begin\n    if (!rst_n) y <= 8'd0;\n    else y <= x ^ 8'hA5;\n  end\nendmodule\n",
            "module xor_mask_op_tb;\n  logic clk=0, rst_n=0; logic [7:0] x=8'hFF, y;\n  always #5 clk = ~clk;\n  xor_mask_op dut(.*);\n  initial begin repeat(2) @(posedge clk); @(negedge clk); rst_n=1; @(posedge clk); #1; if (y!==8'h5A) $fatal(1,\"got=%02h\",y); $display(\"PASS xor_mask_op\"); $finish; end\nendmodule\n",
        ),
    ]
    for nm, w, req_id, clause, sv, tb in ops:
        g = DataflowGraph(f"top_{nm}")
        g.add_node("clk", "input", width=1, clock="clk")
        g.add_node("rst_n", "input", width=1, clock="clk")
        g.add_node("x", "input", width=w, clock="clk")
        g.add_node(nm, "custom_op", width=w, clock="clk", reset="rst_n", req_id=req_id, req_clause=clause, out_port="y")
        g.add_node("out_y", "output", width=w, clock="clk")
        g.add_edge("x", nm, port="x")
        g.add_edge(nm, "out_y", port="in")
        prompt = g.build_custom_op_prompt(nm)
        lint_ok, lerr = _verilator_lint(nm, sv, work_dir)
        sim_ok, serr = _verilator_sim(nm, sv, tb, work_dir) if lint_ok else (False, lerr)
        if lint_ok and sim_ok:
            rows.append(_make_row(SYSTEM_RTL_V3, prompt, f"```systemverilog\n{_ensure_eof_nl(sv)}```", "dg4_custom_op", sim_pass=True, lint_ok=True))
            stats["dg4_pass"] += 1
        else:
            stats["dg4_fail"] += 1
            print(f"SKIP {nm}: lint={lint_ok} sim={sim_ok} msg={serr[:120]}")

    return rows, stats


def _build_graph_plan_rows() -> List[Dict[str, Any]]:
    plans = [
        (
            "Dual-clock 8-bit stream filter crossing from clk_a to clk_b through a custom XOR core.",
            {
                "nodes": [
                    {"id": "in_data", "kind": "input", "width": 8, "clock": "clk_a", "reset": "rst_a_n"},
                    {"id": "xor_core", "kind": "custom_op", "width": 8, "clock": "clk_b", "reset": "rst_b_n", "req_id": "REQ-001", "req_clause": "XOR rotate 8-bit stream", "out_port": "y"},
                    {"id": "out_data", "kind": "output", "width": 8, "clock": "clk_b", "reset": "rst_b_n"},
                ],
                "edges": [
                    {"src": "in_data", "dst": "xor_core", "port": "x", "label": ""},
                    {"src": "xor_core", "dst": "out_data", "port": "in", "label": ""},
                ],
            },
        ),
        (
            "AXI4-Stream beat and packet counter with synchronous clear.",
            build_counter_datapath_from_spec("axis_pkt_counter").to_dict(),
        ),
    ]
    rows: List[Dict[str, Any]] = []
    for desc, obj in plans:
        payload = {"nodes": obj["nodes"], "edges": obj["edges"]}
        prompt = f"Return ONLY a JSON object with keys `nodes` and `edges` to cover: {desc}"
        rows.append(_make_row(SYSTEM_GRAPH_V3, prompt, f"```json\n{json.dumps(payload, indent=2)}\n```", "graph_plan_json", sim_pass=False, lint_ok=True))
    return rows


def main() -> int:
    _OUT_DIR.mkdir(parents=True, exist_ok=True)
    all_rows: List[Dict[str, Any]] = []
    totals: Counter = Counter()

    with tempfile.TemporaryDirectory(prefix="cs_v3_ds_") as td:
        wd = Path(td)
        dg2_rows, dg2_stats = _build_dg2_leaf_rows(wd)
        dg4_rows, dg4_stats = _build_dg4_custom_op_rows(wd)
        gp_rows = _build_graph_plan_rows()
        all_rows.extend(dg2_rows)
        all_rows.extend(dg4_rows)
        all_rows.extend(gp_rows)
        totals.update(dg2_stats)
        totals.update(dg4_stats)
        totals["graph_plan_rows"] = len(gp_rows)

    # Deduplicate by assistant content hash
    deduped: List[Dict[str, Any]] = []
    seen = set()
    for r in all_rows:
        h = hashlib.sha256(r["messages"][-1]["content"].encode("utf-8")).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        deduped.append(r)

    with OUT_JSONL.open("w", encoding="utf-8", newline="\n") as f:
        for r in deduped:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    meta = {
        "out_jsonl": str(OUT_JSONL),
        "total_rows": len(deduped),
        "sim_pass_rows": sum(1 for r in deduped if r["meta"]["sim_pass"]),
        "tb_bleed_rows": sum(1 for r in deduped if has_tb_bleed(r["messages"][-1]["content"])),
        "stats": dict(totals),
    }
    OUT_META.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
