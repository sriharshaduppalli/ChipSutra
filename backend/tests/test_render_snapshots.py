"""Byte-exact output pins for every TB / SVA / lint path.

Refactors of the emitters and linters must not change generated text.
Regenerate only when an output change is intended and reviewed:

    CHIPSUTRA_UPDATE_SNAPSHOTS=1 python -m pytest tests/test_render_snapshots.py
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
from typing import Callable, Dict, List

from coverage_loop import render_hole_sequence
from dv_pack import render_covergroup, render_testplan
from dv_user_config import attach_knobs, merge_with_design, parse_dv_config
from formal_props import ir_from_module, render_sva_from_ir
from rtl_ports import extract_modules
from tb_class_lint import lint_class_sv_tb
from tb_lint import lint_testbench
from tb_model_fill import scoreboard_from_reply
from tb_ral import (
    normalize_csr_list,
    render_sv_csr_sequences,
    render_sv_reg_model,
    render_uvm_frontdoor_seq,
    render_uvm_ral_block,
    render_uvm_reg_adapter,
)
from tb_scale_emit import match_topology_agents
from tb_skeleton import render_class_sv_tb, render_randomized_tb
from tb_uvm_lint import lint_uvm_tb
from tb_uvm_skeleton import render_uvm_smoke_tb, render_uvm_top_only
from tb_vip_stub import render_class_sv_vip_stub

BACKEND = Path(__file__).resolve().parents[1]
DUTS = BACKEND / "scripts" / "eval_suite" / "duts"
SNAP = Path(__file__).resolve().parent / "snapshots" / "render_hashes.json"

EXTRA_RTL = {
    "param_inout": """
module pbus #(parameter WIDTH = 8, parameter DEPTH = 4, parameter A = 1, parameter B = 2,
              parameter C = 3, parameter D = 4, parameter E = 5)(
  input clk, input nreset, input [WIDTH-1:0] din, inout [3:0] io, output [WIDTH-1:0] dout
);
endmodule
""",
    "active_high_reset": """
module ahr(input clock, input reset, input [2:0] a, output reg [2:0] q);
endmodule
""",
    "clockless_wide": """
module wide_xor(input [63:0] a, input [63:0] b, output [63:0] y, output z);
endmodule
""",
    "resetn_hclk": """
module hk(input HCLK, input resetn, input [1:0] sel, output [7:0] o);
endmodule
""",
    "no_outputs": """
module sink(input clk, input rst_n, input [7:0] d);
endmodule
""",
}

CSRS = [
    {"name": "CTRL", "addr": "0x0", "reset": "0x1", "access": "rw",
     "fields": [{"name": "ENABLE", "lsb": 0, "width": 1}]},
    {"name": "STAT", "addr": "0x4", "reset": "0x0", "access": "ro"},
    {"name": "3bad name", "addr": "0x8", "reset": "0x0", "access": "wo"},
]

FILL_REPLY = """```systemverilog
  function void predict(logic [7:0] a, logic [7:0] b);
    expected = a ^ b;
  endfunction
  function bit check(logic [7:0] y);
    return (y === expected);
  endfunction
```"""


def _modules() -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for f in sorted(DUTS.glob("*.sv")):
        out[f.stem] = extract_modules(f.read_text(encoding="utf-8"))[0]
    for key, rtl in EXTRA_RTL.items():
        out[key] = extract_modules(rtl)[0]
    return out


def _outs(mod: dict) -> List[str]:
    return [
        p["name"] for p in mod.get("ports") or []
        if (p.get("direction") or "").lower() in ("output", "out", "inout")
    ]


def _lints(tag: str, sv: str, mod: dict, add: Callable[[str, object], None]) -> None:
    names = [p["name"] for p in mod.get("ports") or []]
    for label, body in (("full", sv), ("half", sv[: len(sv) // 2])):
        add(f"{tag}.lint.{label}", lint_testbench(
            body, dut_name=mod.get("name"), required_ports=names, dut_outputs=_outs(mod)))
        add(f"{tag}.class_lint.{label}", lint_class_sv_tb(
            body, dut_name=mod.get("name"), required_ports=names,
            dut_outputs=_outs(mod), port_specs=mod.get("ports")))
        add(f"{tag}.uvm_lint.{label}", lint_uvm_tb(body, port_specs=mod.get("ports")))


def _with_cfg(mod: dict, raw: dict) -> dict:
    m = copy.deepcopy(mod)
    cfg = parse_dv_config(raw, env=False)
    cfg = merge_with_design(cfg, [m], tb_methodology="sv")
    attach_knobs(m, cfg)
    return m


def build_corpus() -> Dict[str, str]:
    corpus: Dict[str, str] = {}

    def add(key: str, value: object) -> None:
        text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)
        corpus[key] = hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]

    mods = _modules()
    for key, mod in mods.items():
        cls = render_class_sv_tb(copy.deepcopy(mod), cycles=16, seed=1)
        add(f"{key}.class", cls)
        _lints(f"{key}.class", cls, mod, add)
        rnd = render_randomized_tb(copy.deepcopy(mod), cycles=16, seed=3)
        add(f"{key}.randomized", rnd)
        _lints(f"{key}.randomized", rnd, mod, add)
        uvm = render_uvm_smoke_tb(copy.deepcopy(mod), cycles=8)
        add(f"{key}.uvm", uvm)
        _lints(f"{key}.uvm", uvm, mod, add)
        add(f"{key}.uvm_top", render_uvm_top_only(copy.deepcopy(mod), test_name="t_smoke"))
        add(f"{key}.sva", render_sva_from_ir(ir_from_module(mod)))
        add(f"{key}.vip", render_class_sv_vip_stub(copy.deepcopy(mod)))
        add(f"{key}.cg", render_covergroup(mod, "generic"))
        add(f"{key}.plan", render_testplan(mod, "generic", "sv", generated="2026-01-01"))
        names = [p["name"] for p in mod.get("ports") or []]
        add(f"{key}.hole", render_hole_sequence(
            f"cp_{names[-1] if names else 'x'}", dut=mod.get("name") or "", ports=names, pct=12.5))

    for scale_key, raw in (
        ("ip", {"scale": "ip"}),
        ("ip_vip", {"scale": "ip", "require_user_vip": True,
                    "protocol_knobs": {"vip_name": "9 vendor-vip"}}),
        ("processor", {"scale": "processor"}),
        ("subsystem", {"scale": "subsystem", "topology": {
            "agents": [{"name": "apb0", "protocol": "apb"}, {"name": "uart0", "protocol": "uart"}],
            "clocks": ["pclk", "uclk"], "interconnect": "noc0"}}),
        ("ral", {"enable_ral": True, "csr_list": CSRS[:2]}),
    ):
        for key in ("apb_regs", "uart_tx", "alu4", "param_inout"):
            m = _with_cfg(mods[key], raw)
            add(f"{key}.{scale_key}.class", render_class_sv_tb(copy.deepcopy(m), cycles=8, seed=1))
            add(f"{key}.{scale_key}.uvm", render_uvm_smoke_tb(copy.deepcopy(m), cycles=8))

    unknown = {
        "name": "unknown_box",
        "ports": [
            {"name": "a", "direction": "input", "width": "[7:0]"},
            {"name": "b", "direction": "input", "width": "[7:0]"},
            {"name": "y", "direction": "output", "width": "[7:0]"},
        ],
    }
    fill = scoreboard_from_reply(FILL_REPLY, out_name="y")
    add("fill.class", render_class_sv_tb(unknown, cycles=8, seed=1, scoreboard_fill=fill))

    csrs = normalize_csr_list(CSRS)
    add("ral.seq", render_sv_csr_sequences("apb_regs", csrs))
    add("ral.model", render_sv_reg_model("4apb", csrs))
    add("ral.uvm_seq", render_uvm_frontdoor_seq("apb-regs", csrs))
    add("ral.block", render_uvm_ral_block("apb_regs", csrs, base=0x100))
    add("ral.adapter", render_uvm_reg_adapter("", ""))
    add("topology", match_topology_agents(
        [{"name": "1 apb", "protocol": "APB4"}, "uart", {"if": "axi-lite"}, {}],
        ["pclk", "psel", "penable", "paddr", "txd"]))
    for hole in ("", "9lives", "cp-α.bin", "x" * 80):
        add(f"hole.{hole[:12]}", render_hole_sequence(hole, dut="3dut", ports=["a", "lives"]))
    return corpus


def test_render_outputs_unchanged():
    got = build_corpus()
    if os.environ.get("CHIPSUTRA_UPDATE_SNAPSHOTS") == "1":
        SNAP.parent.mkdir(parents=True, exist_ok=True)
        SNAP.write_text(json.dumps(got, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return
    assert SNAP.exists(), f"missing {SNAP.name}; run with CHIPSUTRA_UPDATE_SNAPSHOTS=1"
    want = json.loads(SNAP.read_text(encoding="utf-8"))
    changed = sorted(k for k in want if got.get(k) != want[k])
    added = sorted(set(got) - set(want))
    assert not changed and not added, {"changed": changed[:40], "added": added[:40]}
