"""Interface library (M2): bindings, renderers, protocol checkers.

The Verilator tests prove three things: library agents move traffic on the
eval DUTs without breaking a protocol rule, every rule fires on a scripted
violation (so no checker is tautological), and the existing goldens are held
to the same rules.
"""
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

from dv.contract import contract_from_rtl, contract_from_spec, merge_contracts
from dv.contract.schema import Contract, validate_contract_dict
from dv.interfaces import (
    V1_FAMILIES,
    Binding,
    Signal,
    agent_for,
    attach_protocol_checkers,
    bind_interfaces,
    checker_name,
    render_checker,
    render_protocol_bench,
    render_sv_classes,
    render_uvm_agent,
)
from dv_verify import verify_sv_sources, verilator_bin
from rtl_ports import extract_modules
from tb_skeleton import render_class_sv_tb
from tb_uvm_lint import lint_uvm_tb

DUTS = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite" / "duts"
def needs_verilator(f):
    return pytest.mark.verilator(pytest.mark.skipif(not verilator_bin(), reason="verilator not on PATH")(f))

EXPECTED = {
    "apb_regs": [("apb", "completer")],
    "axi_lite_slave": [("axi_lite", "subordinate")],
    "axis_sink": [("valid_ready", "sink")],
    "uart_tx": [("uart_line", "line_out"), ("strobe_busy", "command_in")],
    "alu4": [("wires", "combinational")],
    "counter_en": [("wires", "clocked")],
}
UNCOVERED = {"ahb_slave": "ahb", "spi_slave": "spi", "i2c_slave": "i2c"}
_VIOLATION = re.compile(r"PROTOCOL VIOLATION \w+ (\w+): .*?\(([\w.$]+)\)")


def _dut(stem: str, **params) -> Tuple[str, dict]:
    rtl = (DUTS / f"{stem}.sv").read_text(encoding="utf-8")
    mod = extract_modules(rtl)[0]
    if params:
        mod["parameters"] = {**(mod.get("parameters") or {}), **params}
    return rtl, mod


def _run(sources: List[Tuple[str, str]], top: str) -> dict:
    return verify_sv_sources(sources, top_module=top, mode="run", sandbox="none")


def _sim_log(res: dict) -> str:
    return res.get("sim_log") or res.get("log") or ""


# --- binding -----------------------------------------------------------------


@pytest.mark.parametrize("stem", sorted(EXPECTED))
def test_eval_duts_bind_to_expected_families(stem):
    _, mod = _dut(stem)
    imap = bind_interfaces(mod)
    assert [(b.family, b.role) for b in imap.bindings] == EXPECTED[stem]
    assert not imap.uncovered


@pytest.mark.parametrize("stem,proto", sorted(UNCOVERED.items()))
def test_uncovered_protocols_are_reported_not_bound_as_wires(stem, proto):
    _, mod = _dut(stem)
    imap = bind_interfaces(mod)
    assert imap.bindings == []
    assert imap.uncovered == proto


def test_every_eval_dut_port_is_claimed_at_most_once():
    for f in sorted(DUTS.glob("*.sv")):
        mod = extract_modules(f.read_text(encoding="utf-8"))[0]
        imap = bind_interfaces(mod)
        ports = [p for b in imap.bindings for p in b.ports()]
        assert len(ports) == len(set(ports)), f.stem
        clk_rst = {b.clock for b in imap.bindings} | {b.reset for b in imap.bindings}
        assert not (set(ports) & (clk_rst - {""})), f.stem


def test_apb_binding_maps_roles_to_ports():
    _, mod = _dut("apb_regs")
    (b,) = bind_interfaces(mod).bindings
    assert b.port("psel") == "PSEL" and b.port("prdata") == "PRDATA"
    assert b.clock == "PCLK" and b.reset == "PRESETn" and b.reset_active_low
    assert b.bits("paddr") == 8 and b.bits("pwdata") == 32
    assert b.active


def test_axi_lite_with_burst_signals_is_not_bound():
    _, mod = _dut("axi_lite_slave")
    mod["ports"] = mod["ports"] + [{"name": "s_axi_awlen", "direction": "input", "width": "[7:0]"}]
    assert all(b.family != "axi_lite" for b in bind_interfaces(mod).bindings)


def test_valid_ready_binds_sink_and_source_on_one_design():
    rtl = """
module pipe(input clk, input rst_n,
  input [7:0] s_axis_tdata, input s_axis_tvalid, output s_axis_tready,
  output [7:0] m_axis_tdata, output m_axis_tvalid, input m_axis_tready);
endmodule
"""
    imap = bind_interfaces(extract_modules(rtl)[0])
    assert [(b.family, b.role) for b in imap.bindings] == [("valid_ready", "sink"), ("valid_ready", "source")]
    src = imap.bindings[1]
    assert src.port("valid") == "m_axis_tvalid" and src.port("ready") == "m_axis_tready"
    assert agent_for("valid_ready").background(src)


def test_uart_bit_period_unknown_disables_framing_rules_and_monitor_measures_it():
    _, mod = _dut("uart_tx")
    line = next(b for b in bind_interfaces(mod).bindings if b.family == "uart_line")
    assert line.params["clks_per_bit"] == 0
    assert any("bit period unknown" in n for n in line.notes)
    ids = {r.id for r in agent_for("uart_line").rules(line)}
    assert ids == {"U1"}
    a = agent_for("uart_line")
    assert a.monitor_state(line) == ["int unsigned bit_p = 0;"]
    observe = "\n".join(a.observe(line))
    assert "if (bit_p == 0) begin" in observe and "bit period measured from the start bit" in observe


def test_uart_monitor_drops_a_frame_cut_short_by_reset():
    _, mod = _dut("uart_tx", CLKS_PER_BIT=4)
    line = next(b for b in bind_interfaces(mod).bindings if b.family == "uart_line")
    observe = "\n".join(agent_for("uart_line").observe(line))
    assert "if (vif.rst_n === 1'b0) begin discard = 1'b1; return; end" in observe
    sv = render_sv_classes(line, prefix="u", if_name="u_if")
    assert "observe(t);\n      if (discard) continue;" in sv


def test_uart_bit_period_prefers_spec_over_rtl_parameter():
    _, mod = _dut("uart_tx", CLKS_PER_BIT=4)
    rtl_only = next(b for b in bind_interfaces(mod).bindings if b.family == "uart_line")
    assert rtl_only.params == {"clks_per_bit": 4, "clks_per_bit_source": "RTL parameter CLKS_PER_BIT"}
    spec = next(b for b in bind_interfaces(mod, clks_per_bit=8).bindings if b.family == "uart_line")
    assert spec.params["clks_per_bit"] == 8 and spec.params["clks_per_bit_source"] == "specification"
    assert {r.id for r in agent_for("uart_line").rules(spec)} == {"U1", "U2"}


def test_unknown_family_raises():
    with pytest.raises(ValueError):
        agent_for("ahb")


def test_v1_family_list():
    assert set(V1_FAMILIES) == {"axi_lite", "apb", "uart_line", "strobe_busy", "valid_ready", "wires"}


# --- contract ----------------------------------------------------------------


def test_contract_from_rtl_records_interfaces():
    rtl, _ = _dut("apb_regs")
    c = contract_from_rtl(rtl, file_name="apb_regs.sv")
    (row,) = c.interfaces
    assert row["protocol"] == "apb" and row["role"] == "completer" and row["src"] == "rtl:apb_regs.sv"
    assert row["signals"]["psel"] == "PSEL"
    assert c.summary()["interfaces"] == [{"name": "apb", "protocol": "apb", "role": "completer"}]
    assert c.validate() == []
    assert Contract.from_dict(c.to_dict()).interfaces == c.interfaces


def test_contract_validation_rejects_interface_on_missing_port():
    rtl, _ = _dut("apb_regs")
    d = contract_from_rtl(rtl).to_dict()
    d["interfaces"][0]["signals"]["psel"] = "NOT_A_PORT"
    assert any("NOT_A_PORT" in p for p in validate_contract_dict(d))
    d["interfaces"] = [{"signals": {}}]
    assert "interface without a name or protocol" in validate_contract_dict(d)


def test_merge_takes_uart_bit_period_from_the_spec():
    rtl, _ = _dut("uart_tx")
    rtl_c = contract_from_rtl(rtl)
    line = next(r for r in rtl_c.interfaces if r["protocol"] == "uart_line")
    assert line["params"]["clks_per_bit"] == 0 and line["notes"]
    spec_c = contract_from_spec("The UART runs from a 40 MHz clock at 115200 baud, 8N1.\n")
    assert spec_c.timing.clks_per_bit
    merged = merge_contracts(spec_c, rtl_c)
    mline = next(r for r in merged.interfaces if r["protocol"] == "uart_line")
    assert mline["params"]["clks_per_bit"] == spec_c.timing.clks_per_bit
    assert mline["notes"] == []
    assert line["params"]["clks_per_bit"] == 0


# --- rendering ---------------------------------------------------------------


def _bound(stem: str, **params) -> Tuple[str, dict, List[Binding]]:
    rtl, mod = _dut(stem, **params)
    return rtl, mod, bind_interfaces(mod).bindings


def test_rendering_is_deterministic():
    _, mod, binds = _bound("axi_lite_slave")
    assert render_protocol_bench(mod) == render_protocol_bench(mod)
    assert render_uvm_agent(binds[0], prefix="p", if_name="p_if") == render_uvm_agent(binds[0], prefix="p", if_name="p_if")


def test_passive_binding_renders_monitor_only():
    _, _, binds = _bound("uart_tx", CLKS_PER_BIT=4)
    line = next(b for b in binds if b.family == "uart_line")
    assert not line.active
    sv = render_sv_classes(line, prefix="u_line", if_name="u_if")
    assert "class u_line_monitor;" in sv and "u_line_driver" not in sv
    uvm = render_uvm_agent(line, prefix="u_line", if_name="u_if")
    assert "u_line_sequencer" not in uvm and "class u_line_agent extends uvm_agent;" in uvm


@pytest.mark.parametrize("stem", sorted(EXPECTED))
def test_monitors_and_checkers_never_drive_pins(stem):
    _, mod, binds = _bound(stem, CLKS_PER_BIT=4) if stem == "uart_tx" else _bound(stem)
    for b in binds:
        observe = "\n".join(agent_for(b.family).observe(b))
        assert not re.search(r"\bvif\s*\.\s*\w+\s*=(?!=)", observe), b.family
        chk = render_checker(b, prefix="x")
        assert not re.search(r"^\s*(output|inout)\b", chk, re.M)
        assert "assign " not in chk


@pytest.mark.parametrize("stem", sorted(EXPECTED))
def test_rule_ids_unique_and_x_checks_flagged(stem):
    _, mod, binds = _bound(stem, CLKS_PER_BIT=4) if stem == "uart_tx" else _bound(stem)
    for b in binds:
        rules = agent_for(b.family).rules(b)
        ids = [r.id for r in rules]
        assert len(ids) == len(set(ids))
        for r in rules:
            if "$isunknown" in "\n".join(r.body):
                assert r.four_state_only, (b.family, r.id)
            else:
                assert not r.four_state_only, (b.family, r.id)


def test_every_eval_binding_renders_uvm_that_passes_uvm_lint():
    for f in sorted(DUTS.glob("*.sv")):
        mod = extract_modules(f.read_text(encoding="utf-8"))[0]
        imap = bind_interfaces(mod)
        if not imap.bindings:
            continue
        uvm = render_protocol_bench(mod, imap, methodology="uvm")
        ok, issues = lint_uvm_tb(uvm, port_specs=mod.get("ports"))
        assert ok and issues == [], (f.stem, issues)
        assert '$display("PASS' not in uvm


def test_protocol_bench_states_it_has_no_functional_oracle():
    _, mod, _ = _bound("apb_regs")
    sv = render_protocol_bench(mod)
    assert "No functional oracle" in sv and "no functional oracle" in sv
    assert "mismatch" not in sv.lower()


def test_protocol_bench_argument_errors():
    _, mod, _ = _bound("apb_regs")
    with pytest.raises(ValueError):
        render_protocol_bench(mod, methodology="ovm")
    _, spi, _ = _bound("spi_slave")
    with pytest.raises(ValueError):
        render_protocol_bench(spi)


def test_attach_needs_a_module():
    _, mod, binds = _bound("apb_regs")
    with pytest.raises(ValueError):
        attach_protocol_checkers("// no module here", mod, binds)
    assert attach_protocol_checkers("module t; endmodule", mod, []) == "module t; endmodule"


# --- Verilator: library benches on the eval DUTs ------------------------------


_UART_CROSSCHECK = """    begin
      uart_tx_cmd_txn c;
      uart_tx_tx_line_txn l;
      if (mon_cmd.seen != 8) begin $display("FAIL: %0d commands accepted, expected 8", mon_cmd.seen); errors++; end
      while (mb_cmd.try_get(c)) begin
        if (!mb_tx_line.try_get(l)) begin $display("FAIL: no frame for 0x%02h", c.data); errors++; end
        else if (l.data !== c.data || !l.framing_ok) begin
          $display("FAIL: frame decoded as 0x%02h for command 0x%02h", l.data, c.data);
          errors++;
        end
      end
    end
"""


@needs_verilator
@pytest.mark.parametrize("stem", sorted(EXPECTED))
def test_library_protocol_bench_passes_on_eval_dut(stem):
    rtl, mod = _dut(stem, CLKS_PER_BIT=4) if stem == "uart_tx" else _dut(stem)
    tb = render_protocol_bench(mod, transactions=8, seed=3)
    if stem == "uart_tx":
        first = tb.index("    errors += chk_")
        tb = tb[:first] + _UART_CROSSCHECK + tb[first:]
    res = _run([(f"{stem}.sv", rtl), ("tb.sv", tb)], f"{mod['name']}_protocol_tb")
    log = _sim_log(res)
    assert res["ok"], log[-2000:]
    assert "PROTOCOL VIOLATION" not in log


@needs_verilator
def test_uart_framing_error_in_the_dut_is_caught():
    rtl, mod = _dut("uart_tx", CLKS_PER_BIT=4)
    stop = "tx <= 1'b1; bit_idx <= 4'd9; // stop"
    assert stop in rtl
    bad = rtl.replace(stop, "tx <= 1'b0; bit_idx <= 4'd9; // stop")
    res = _run([("uart_tx.sv", bad), ("tb.sv", render_protocol_bench(mod))], "uart_tx_protocol_tb")
    log = _sim_log(res)
    assert res["ok"] is False
    assert {m.group(1) for m in _VIOLATION.finditer(log)} == {"U2"}
    assert "stop bit is not high at mid-bit" in log


# --- Verilator: every rule fires on a scripted violation ----------------------


def _b(family: str, role: str, sigs: Dict[str, int], params: Optional[dict] = None) -> Binding:
    return Binding(family, family, role, {r: Signal(r, r, w, "input") for r, w in sigs.items()}, clock="clk", params=params or {})


_APB = _b("apb", "completer", dict(psel=1, penable=1, pwrite=1, paddr=8, pwdata=32, prdata=32, pready=1, pslverr=1))
_AXI = _b("axi_lite", "subordinate", dict(
    awaddr=4, awvalid=1, awready=1, wdata=32, wstrb=4, wvalid=1, wready=1, bresp=2, bvalid=1, bready=1,
    araddr=4, arvalid=1, arready=1, rdata=32, rresp=2, rvalid=1, rready=1))
_VR = _b("valid_ready", "sink", dict(valid=1, ready=1, data=8, last=1))
_SB = _b("strobe_busy", "command_in", dict(start=1, data=8, busy=1), {"accept_latency": 2})
_UART = _b("uart_line", "line_out", dict(line=1), {"clks_per_bit": 4})

_SETUP = dict(psel=1, penable=0, pwrite=1, paddr=4, pwdata=5)
_IDLE = dict(psel=0, penable=0, pready=0)


def _frame(byte: int, *, stop: int = 1, glitch: bool = False) -> List[dict]:
    bits = [0] * 4 if not glitch else [0, 1, 1, 1]
    for i in range(8):
        bits += [(byte >> i) & 1] * 4
    bits += [stop] * 4 + [1] * 4
    return [dict(line=1)] * 3 + [dict(line=v) for v in bits]


SCENARIOS = [
    ("apb_legal", _APB, [_IDLE, _SETUP, dict(penable=1), dict(pready=1), _IDLE,
                         dict(psel=1, pwrite=0, paddr=8), dict(penable=1, pready=1, prdata=7), _IDLE], None),
    ("apb_no_setup", _APB, [_IDLE, dict(psel=1, penable=1, pready=1), _IDLE], "A1"),
    ("apb_setup_held", _APB, [_IDLE, _SETUP, _SETUP, dict(penable=1, pready=1), _IDLE], "A2"),
    ("apb_addr_moved", _APB, [_IDLE, _SETUP, dict(penable=1, paddr=8, pready=1), _IDLE], "A2"),
    ("apb_abandoned", _APB, [_IDLE, _SETUP, dict(penable=1), dict(psel=0, penable=0)], "A3"),
    ("apb_wait_change", _APB, [_IDLE, _SETUP, dict(penable=1), dict(pwdata=6), dict(pready=1), _IDLE], "A3"),
    ("apb_enable_held", _APB, [_IDLE, _SETUP, dict(penable=1, pready=1), dict(pready=1), _IDLE], "A4"),
    ("axi_write", _AXI, [{}, dict(awvalid=1, awaddr=4, wvalid=1, wdata=9), dict(awready=1, wready=1),
                         dict(awvalid=0, wvalid=0, awready=0, wready=0, bready=1), dict(bvalid=1),
                         dict(bvalid=0, bready=0)], None),
    ("axi_split_write", _AXI, [{}, dict(awvalid=1, awaddr=4), dict(awready=1),
                               dict(awvalid=0, awready=0, wvalid=1, wdata=3), dict(wready=1),
                               dict(wvalid=0, wready=0, bready=1, bvalid=1), dict(bvalid=0, bready=0)], None),
    ("axi_read", _AXI, [{}, dict(arvalid=1, araddr=8), dict(arready=1), dict(arvalid=0, arready=0, rready=1),
                        dict(rvalid=1, rdata=5), dict(rvalid=0, rready=0)], None),
    ("axi_aw_dropped", _AXI, [{}, dict(awvalid=1), dict(awvalid=0)], "X1"),
    ("axi_aw_moved", _AXI, [{}, dict(awvalid=1, awaddr=4), dict(awaddr=8), dict(awready=1),
                            dict(awvalid=0, awready=0)], "X2"),
    ("axi_b_unasked", _AXI, [{}, dict(bvalid=1), dict(bready=1), dict(bvalid=0, bready=0)], "X3"),
    ("axi_b_before_w", _AXI, [{}, dict(awvalid=1), dict(awready=1), dict(awvalid=0, awready=0, bvalid=1, bready=1),
                              dict(bvalid=0, bready=0)], "X3"),
    ("axi_r_unasked", _AXI, [{}, dict(rvalid=1, rready=1), dict(rvalid=0, rready=0)], "X3"),
    ("vr_legal", _VR, [{}, dict(valid=1, data=5), dict(ready=1), dict(valid=0, ready=0),
                       dict(valid=1, data=6, ready=1), dict(valid=0, ready=0)], None),
    ("vr_dropped", _VR, [{}, dict(valid=1, data=5), dict(valid=0)], "VR1"),
    ("vr_moved", _VR, [{}, dict(valid=1, data=5), dict(data=6), dict(ready=1), dict(valid=0, ready=0)], "VR2"),
    ("sb_legal", _SB, [{}, dict(start=1, data=3), dict(start=0, busy=1), {}, dict(busy=0)], None),
    ("sb_spontaneous", _SB, [{}, {}, dict(busy=1), dict(busy=0)], "SB1"),
    ("sb_late", _SB, [{}, dict(start=1), dict(start=0), {}, {}, {}, dict(busy=1)], "SB1"),
    ("uart_legal", _UART, _frame(0x55), None),
    ("uart_bad_stop", _UART, _frame(0x55, stop=0), "U2"),
    ("uart_start_glitch", _UART, _frame(0x55, glitch=True), "U2"),
]


def _scripted_harness() -> str:
    mods, decls, insts, init = [], [], [], []
    for key, b, _, _ in SCENARIOS:
        mods.append(render_checker(b, prefix=key))
        conns = [".clk(clk)", ".rst_active(1'b0)"]
        for r, s in b.signals.items():
            decls.append(f"  logic [{s.bits - 1}:0] {key}_{r};")
            init.append(f"    {key}_{r} = '0;")
            conns.append(f".{r}({key}_{r})")
        insts.append(f"  {checker_name(key)} c_{key} ({', '.join(conns)});")
    steps = []
    for t in range(max(len(s[2]) for s in SCENARIOS)):
        for key, b, seq, _ in SCENARIOS:
            if t < len(seq):
                steps += [f"    {key}_{r} = {b.bits(r)}'d{v};" for r, v in seq[t].items()]
        steps += ["    @(posedge clk);", "    #1;"]
    report = [f'    $display("SCEN {key} %0d", c_{key}.violations);' for key, *_ in SCENARIOS]
    return "\n".join([
        "`timescale 1ns / 1ps", *mods, "module chk_tb;", "  logic clk = 1'b0;", "  always #5 clk = ~clk;",
        *decls, *insts, "  initial begin", *init, "    @(posedge clk);", "    #1;", *steps,
        "    repeat (2) @(posedge clk);", *report, '    $display("PASS: scripted scenarios done");', "    $finish;",
        "  end", "endmodule", "",
    ])


@needs_verilator
def test_every_rule_fires_on_a_scripted_violation_and_legal_traffic_is_quiet():
    res = _run([("chk_tb.sv", _scripted_harness())], "chk_tb")
    log = _sim_log(res)
    counts = {m.group(1): int(m.group(2)) for m in re.finditer(r"SCEN (\w+) (\d+)", log)}
    assert len(counts) == len(SCENARIOS), log[-2000:]
    fired: Dict[str, set] = {}
    for m in _VIOLATION.finditer(log):
        inst = m.group(2).split(".")[1] if "." in m.group(2) else m.group(2)
        fired.setdefault(inst[2:], set()).add(m.group(1))
    for key, _, _, rule in SCENARIOS:
        if rule is None:
            assert counts[key] == 0, (key, fired.get(key))
        else:
            assert counts[key] > 0 and fired.get(key) == {rule}, (key, fired.get(key))


# --- Verilator: the goldens under the same protocol rules ----------------------


def _golden_with_checkers(stem: str, families: set, **params) -> Tuple[dict, str]:
    rtl, mod = _dut(stem)
    tb = render_class_sv_tb(dict(mod), cycles=16, seed=1)
    pmod = {**mod, "parameters": {**(mod.get("parameters") or {}), **params}} if params else mod
    binds = [b for b in bind_interfaces(pmod).bindings if b.family in families]
    assert binds
    top = re.findall(r"^module\s+(\w+)", tb, re.M)[-1]
    return _run([(f"{stem}.sv", rtl), ("tb.sv", attach_protocol_checkers(tb, mod, binds))], top), tb


@needs_verilator
@pytest.mark.parametrize("stem,families,params", [
    ("axi_lite_slave", {"axi_lite"}, {}),
    ("uart_tx", {"uart_line"}, {"CLKS_PER_BIT": 4}),
    ("counter_en", {"wires"}, {}),
])
def test_golden_bench_respects_the_protocol_checkers(stem, families, params):
    res, _ = _golden_with_checkers(stem, families, **params)
    log = _sim_log(res)
    assert res["ok"], log[-2000:]
    assert "PROTOCOL VIOLATION" not in log


@needs_verilator
@pytest.mark.parametrize("stem,families,rules", [
    ("apb_regs", {"apb"}, {"A1", "A4"}),
    ("axis_sink", {"valid_ready"}, {"VR1", "VR2"}),
])
def test_known_golden_protocol_findings_are_exactly_these(stem, families, rules):
    """Golden findings that M3 fixes by rebuilding the goldens on library agents.

    The APB golden holds PENABLE for two edges, so each access runs twice, and
    its first transfer has no setup edge. The stream golden drives valid and
    data at random regardless of ready. When M3 lands this test must change
    to the clean-golden test above; any other rule firing is a new finding.
    """
    res, _ = _golden_with_checkers(stem, families)
    log = _sim_log(res)
    assert res["ok"] is False
    assert {m.group(1) for m in _VIOLATION.finditer(log)} == rules, log[-2000:]
    assert "protocol violation(s) in" in log
