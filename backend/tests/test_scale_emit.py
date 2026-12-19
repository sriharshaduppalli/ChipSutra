"""IP / subsystem scale emitters. Block goldens stay unchanged."""
import pytest

from dv_user_config import attach_knobs, parse_dv_config
from rtl_ports import extract_modules
from tb_class_lint import lint_class_sv_tb
from tb_dut_goldens import try_render_special_class_tb
from tb_scale_emit import match_topology_agents, protocol_from_port_names, scale_of
from tb_skeleton import render_class_sv_tb

APB = """
module apb_regs(
  input pclk, input presetn, input psel, input penable, input pwrite,
  input [7:0] paddr, input [31:0] pwdata, output pready, output [31:0] prdata
);
endmodule
"""


def _mod():
    return extract_modules(APB)[0]


def _lint(sv, mod):
    ports = [p["name"] for p in mod["ports"]]
    outs = [
        p["name"]
        for p in mod["ports"]
        if (p.get("direction") or "").lower() in ("output", "out", "inout")
    ]
    ok, issues = lint_class_sv_tb(
        sv,
        dut_name=mod["name"],
        required_ports=ports,
        dut_outputs=outs,
        port_specs=mod["ports"],
    )
    assert ok, issues


def test_block_scale_has_no_ip_extras():
    mod = _mod()
    sv = render_class_sv_tb(mod, cycles=8, seed=1)
    assert "model_reg [0:3]" in sv
    assert "apb_regs_agent_cfg" not in sv
    assert "apb_regs_vseq" not in sv
    _lint(sv, mod)


def test_ip_scale_emits_vip_four_parts():
    mod = _mod()
    cfg = parse_dv_config({"scale": "ip"}, env=False)
    attach_knobs(mod, cfg)
    assert scale_of(mod) == "ip"
    sv = try_render_special_class_tb(mod, cycles=8, seed=1)
    assert sv
    assert "apb_regs_agent_cfg" in sv
    assert "is_active" in sv
    assert "apb_regs_checker" in sv
    assert "covergroup" in sv
    assert "model_reg [0:3]" in sv  # no user map → eval-compatible model
    assert "apb_regs_vseq" not in sv
    _lint(sv, mod)


def test_subsystem_matches_apb_skips_uart():
    mod = _mod()
    cfg = parse_dv_config(
        {
            "scale": "subsystem",
            "topology": {
                "agents": [
                    {"name": "apb0", "protocol": "apb"},
                    {"name": "uart0", "protocol": "uart"},
                ],
                "clocks": ["pclk", "uclk"],
            },
        },
        env=False,
    )
    attach_knobs(mod, cfg)
    sv = try_render_special_class_tb(mod, cycles=8, seed=1)
    assert sv
    assert "apb_regs_vseq" in sv
    assert "matched DUT ports" in sv
    assert "SKIP agent uart0" in sv
    assert "uart0_ss_agent" in sv
    assert "do not invent RTL" in sv.lower() or "do not invent" in sv.lower()
    assert "CDC:" in sv
    # Did not invent a UART DUT or extra APB slave
    assert sv.lower().count("module apb_regs") == 0 or "apb_regs dut" in sv
    assert "uart_tx" not in sv
    _lint(sv, mod)


def test_match_agents_from_ports():
    names = ["pclk", "psel", "penable", "pwrite", "paddr"]
    assert protocol_from_port_names(names) == "apb"
    agents = match_topology_agents(
        [{"name": "apb0", "protocol": "apb"}, {"name": "spi0", "protocol": "spi"}],
        names,
    )
    by = {a["name"]: a["matched"] for a in agents}
    assert by["apb0"] is True
    assert by["spi0"] is False


def test_uvm_ip_has_active_cfg_and_vip_sketch():
    from tb_uvm_lint import lint_uvm_tb
    from tb_uvm_skeleton import render_uvm_smoke_tb

    mod = _mod()
    cfg = parse_dv_config({"scale": "ip", "require_user_vip": True}, env=False)
    attach_knobs(mod, cfg)
    sv = render_uvm_smoke_tb(mod, cycles=8)
    assert "Commercial VIP integration" in sv
    assert "uvm_active_passive_enum is_active" in sv
    assert "do not copy vendor source" in sv
    ok, issues = lint_uvm_tb(sv, port_specs=mod["ports"])
    assert ok, issues


def test_ip_apb_verilator_if_present():
    from pathlib import Path

    from dv_verify import verify_testbench

    rtl_path = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite" / "duts" / "apb_regs.sv"
    rtl = rtl_path.read_text(encoding="utf-8")
    mod = extract_modules(rtl)[0]
    cfg = parse_dv_config({"scale": "ip"}, env=False)
    attach_knobs(mod, cfg)
    sv = try_render_special_class_tb(mod, cycles=8, seed=1)
    result = verify_testbench([("apb_regs.sv", rtl)], sv, tb_name="apb_regs_tb.sv", mode="run")
    if result.get("skipped") or result.get("reason") == "verilator_not_on_path":
        return

    # If the sandbox could not set up (unprivileged user namespaces disabled in a
    # container or on an Ubuntu runner), the run is not a statement about the
    # testbench. Skip with the reason the probe recorded, rather than failing on
    # an error that names the tool and misleads the next reader.
    degraded = result.get("sandbox_degraded")
    if degraded:
        pytest.skip(f"sandbox unavailable in this environment: {degraded}")

    if result.get("ok") is not True or result.get("sim_pass") is not True:
        diag = [
            f"reason={result.get('reason')}",
            f"returncode={result.get('returncode')}",
            f"sandbox={result.get('sandbox')}",
            f"mode={result.get('mode')}",
            f"top={result.get('top_module')}",
            f"tb_chars={len(sv)}",
            f"errors={result.get('errors')}",
            f"command={' '.join(str(c) for c in (result.get('command') or []))}",
            "--- build log tail ---",
            (result.get("log") or "")[-3000:],
            "--- sim log ---",
            (result.get("sim_log") or "(none)")[-2000:],
        ]
        pytest.fail("\n".join(diag))


def test_ip_apb_builds_and_runs_without_the_sandbox():
    """The IP-scale emitter, tested without coupling to sandbox mechanics.

    `test_ip_apb_verilator_if_present` above runs inside the sandbox, which makes
    it depend on whether unprivileged user namespaces work on the host. That is
    the sandbox's concern, covered by tests/test_dv_sandbox.py, not the emitter's.

    This test asserts what the emitter actually owns: the generated IP-scale
    testbench compiles and simulates. Verified on Linux and Windows.
    """
    from pathlib import Path

    from dv_verify import verilator_bin, verify_testbench

    if not verilator_bin():
        pytest.skip("verilator not installed")

    rtl_path = Path(__file__).resolve().parents[1] / "scripts" / "eval_suite" / "duts" / "apb_regs.sv"
    rtl = rtl_path.read_text(encoding="utf-8")
    mod = extract_modules(rtl)[0]
    cfg = parse_dv_config({"scale": "ip"}, env=False)
    attach_knobs(mod, cfg)
    sv = try_render_special_class_tb(mod, cycles=8, seed=1)
    assert sv and "covergroup" in sv, "IP scale must emit a covergroup"

    result = verify_testbench(
        [("apb_regs.sv", rtl)], sv, tb_name="apb_regs_tb.sv", mode="run", sandbox="none"
    )
    assert result.get("ok") is True, (
        f"reason={result.get('reason')} errors={result.get('errors')}\n"
        f"{(result.get('log') or '')[-2000:]}"
    )
    assert result.get("sim_pass") is True, result.get("sim_log")
