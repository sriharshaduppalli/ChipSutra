from pathlib import Path

from formal_pack import build_formal_pack
from formal_props import build_auto_formal, infer_properties, ir_from_module, rtl_has_sva
from rtl_ports import extract_modules

DUTS = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite" / "duts"


def test_counter_hold_and_reset_not_tautology():
    rtl = (DUTS / "counter_en.sv").read_text(encoding="utf-8")
    pack = build_auto_formal(rtl_text=rtl)
    names = {p["name"] for p in pack["properties"]}
    assert "p_hold_when_disabled" in names
    assert "p_rst_clears" in names
    assert "1'b1" not in pack["sva"] or "TODO" in pack["sva"]
    assert "bind counter_en" in pack["sva"]
    assert "enable" in pack["sva"] and "count" in pack["sva"]
    assert pack["has_clocked_props"]


def test_fifo_mutex_and_idle():
    rtl = (DUTS / "sync_fifo8.sv").read_text(encoding="utf-8")
    pack = build_auto_formal(rtl_text=rtl)
    names = {p["name"] for p in pack["properties"]}
    assert "p_not_empty_and_full" in names
    assert "p_idle_holds_count" in names
    assert "awvalid" not in pack["sva"]


def test_combo_mux_no_invented_clock():
    rtl = (DUTS / "mux_4to1.sv").read_text(encoding="utf-8")
    pack = build_auto_formal(rtl_text=rtl)
    assert pack["has_clocked_props"] is False
    assert "input logic clk" not in pack["sva"]
    assert "invent" in " ".join(pack["notes"]).lower() or "clock" in pack["sva"].lower()


def test_spec_inline_ports_map_enable():
    pack = build_formal_pack(
        "Clock clk, active-low reset rst_n, input enable, output count[7:0]. "
        "REQ-1: increment when enable is high.",
        dut="counter",
        depth=12,
    )
    assert "counter_sva" in pack["sva"]
    assert "p_hold_when_disabled" in pack["sva"]
    assert "TODO REQ" in pack["sva"] or "c_REQ" in pack["sva"]
    assert "property p_REQ" not in pack["sva"] or "1'b1" not in pack["sva"]


def test_unmapped_req_is_comment_not_assert():
    ir = {
        "dut": "alu4",
        "clocks": ["clk"],
        "resets": ["rst_n"],
        "ports": [
            {"name": "clk", "direction": "input"},
            {"name": "rst_n", "direction": "input"},
            {"name": "a", "direction": "input"},
        ],
        "requirements": [{"id": "REQ-9", "kind": "functional", "text": "shall implement IEEE 754 divide"}],
    }
    props = infer_properties(ir)
    kinds = {p["name"]: p["kind"] for p in props}
    assert kinds.get("todo_REQ_9") == "comment"
    assert not any(p["kind"] == "assert" and "754" in p["sv"] for p in props)


def test_rtl_has_sva():
    assert rtl_has_sva("assert property (@(posedge clk) 1);")
    assert not rtl_has_sva("module foo; endmodule")


def test_ir_from_parsed_module():
    rtl = (DUTS / "counter_en.sv").read_text(encoding="utf-8")
    ir = ir_from_module(extract_modules(rtl)[0])
    assert ir["dut"] == "counter_en"
    assert "clk" in ir["clocks"]

def test_sva_port_order_is_stable_across_hash_seeds():
    import os
    import subprocess
    import sys

    code = (
        "import sys; sys.path.insert(0, '.');"
        "from formal_props import build_auto_formal;"
        "print(build_auto_formal(rtl_text=open('scripts/eval_suite/duts/sync_fifo8.sv').read())['sva'])"
    )
    root = Path(__file__).resolve().parents[1]
    outs = {
        subprocess.run(
            [sys.executable, "-c", code], cwd=root, capture_output=True, text=True,
            env={**os.environ, "PYTHONHASHSEED": seed}, check=True,
        ).stdout
        for seed in ("1", "2", "3")
    }
    assert len(outs) == 1
