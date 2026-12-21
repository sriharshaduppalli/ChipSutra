"""A Verilator launcher outage is reported as "not verified", never as a bench or DUT verdict.

Seen live on Windows: the WSL shim died mid-run and printed
"Catastrophic failure / Error code: Wsl/Service/E_UNEXPECTED". Generate read that as a
syntax error, ran two LLM repair rounds on a bench that passes unchanged, and reported
sim_pass False. Mutation scoring had the same hole: any falsy run counted as a kill.
"""
import dv_mutation
import dv_sandbox
import dv_verify
from dv_verify import (
    TOOLCHAIN_REASON,
    is_toolchain_failure,
    toolchain_failure,
    verify_skip_message,
    verify_testbench,
)

WSL_OUTAGE = "Catastrophic failure \nError code: Wsl/Service/E_UNEXPECTED"
RTL = [("dut.sv", "module dut(input logic a, output logic y); assign y = a; endmodule\n")]
TB = "module dut_tb; initial begin $display(\"PASS\"); $finish; end endmodule\n"


def test_launcher_outages_are_recognised():
    assert toolchain_failure(WSL_OUTAGE) == "Catastrophic failure"
    assert toolchain_failure("There is no distribution with the supplied name.")
    assert toolchain_failure("'verilator' is not recognized as an internal or external command,")
    assert toolchain_failure("sh: 1: exec: verilator: not found")
    assert toolchain_failure("bash: line 1: ./obj_dir/Vdut_tb: cannot execute: exec format error")


def test_verdicts_and_diagnostics_are_never_reclassified():
    assert toolchain_failure("") is None
    assert toolchain_failure("%Error: dut_tb.sv:3:1: syntax error, unexpected endmodule") is None
    assert toolchain_failure(WSL_OUTAGE + "\n%Error: Exiting due to 1 error(s)") is None
    assert toolchain_failure(WSL_OUTAGE + "\nFAIL: y mismatch") is None
    assert toolchain_failure(WSL_OUTAGE + "\nPASS: dut_tb OK") is None
    assert toolchain_failure("sh: exec: python: not found") is None


def _fake_tools(monkeypatch, responses):
    calls = []

    def fake_run(_tmp, cmd, timeout_s, mode):
        calls.append(cmd)
        return responses[min(len(calls), len(responses)) - 1]

    monkeypatch.setattr(dv_verify, "verilator_bin", lambda: "verilator")
    monkeypatch.setattr(dv_sandbox, "run_sandboxed", fake_run)
    return calls


def test_build_outage_is_skipped_not_failed(monkeypatch):
    _fake_tools(monkeypatch, [{"ok": False, "returncode": 4294967295, "stdout": WSL_OUTAGE, "stderr": ""}])
    r = verify_testbench(RTL, TB, tb_name="dut_tb.sv", mode="run", sandbox="none")
    assert r["reason"] == TOOLCHAIN_REASON and is_toolchain_failure(r)
    assert r["skipped"] is True and r["ok"] is None and r["sim_pass"] is None
    assert r["errors"] == [] and r["toolchain_error"] == "Catastrophic failure"
    assert "not verified" in verify_skip_message(r)


def test_sim_launch_outage_is_skipped_not_failed(monkeypatch):
    calls = _fake_tools(monkeypatch, [
        {"ok": True, "returncode": 0, "stdout": "", "stderr": ""},
        {"ok": False, "returncode": 1, "stdout": WSL_OUTAGE, "stderr": ""},
    ])
    r = verify_testbench(RTL, TB, tb_name="dut_tb.sv", mode="run", sandbox="none")
    assert len(calls) == 2
    assert r["reason"] == TOOLCHAIN_REASON and r["skipped"] is True and r["sim_pass"] is None


def test_real_compile_error_still_fails(monkeypatch):
    _fake_tools(monkeypatch, [{
        "ok": False, "returncode": 1,
        "stdout": "%Error: dut_tb.sv:1:5: syntax error\n%Error: Exiting due to 1 error(s)", "stderr": "",
    }])
    r = verify_testbench(RTL, TB, tb_name="dut_tb.sv", mode="compile", sandbox="none")
    assert r["reason"] == "verilator_failed" and r["ok"] is False and not r["skipped"]
    assert r["errors"]


def test_real_sim_failure_still_fails(monkeypatch):
    _fake_tools(monkeypatch, [
        {"ok": True, "returncode": 0, "stdout": "", "stderr": ""},
        {"ok": True, "returncode": 0, "stdout": "FAIL: y expected 1 got 0", "stderr": ""},
    ])
    r = verify_testbench(RTL, TB, tb_name="dut_tb.sv", mode="run", sandbox="none")
    assert r["reason"] == "sim_failed" and r["sim_pass"] is False


def test_missing_verilator_message_unchanged():
    assert verify_skip_message({"skipped": True, "reason": "verilator_not_on_path"}) == (
        "Verilator not installed — skipped"
    )


def _outage():
    return {"ok": None, "skipped": True, "reason": TOOLCHAIN_REASON, "toolchain_error": "Catastrophic failure"}


def test_mutant_outage_is_neither_kill_nor_survivor():
    assert dv_mutation._classify_mutant_run("m0", _outage())["status"] == "tool_error"
    assert dv_mutation._classify_mutant_run("m1", {"ok": False, "reason": "sim_failed"})["status"] == "killed"


def test_mutation_outage_on_baseline_is_skipped(monkeypatch):
    monkeypatch.setattr(dv_mutation, "verilator_bin", lambda: "verilator")
    monkeypatch.setattr(dv_mutation, "verify_testbench", lambda *a, **k: _outage())
    r = dv_mutation.mutation_test(RTL[0][1], TB)
    assert r["skipped"] is True and r["reason"] == TOOLCHAIN_REASON and "kill_rate" not in r


def test_mutation_outages_leave_the_denominator(monkeypatch):
    clean = {"ok": True, "reason": "pass", "sim_pass": True}
    killed = {"ok": False, "reason": "sim_failed", "sim_pass": False}
    seq = iter([clean, killed, _outage(), _outage()])
    monkeypatch.setattr(dv_mutation, "verilator_bin", lambda: "verilator")
    monkeypatch.setattr(dv_mutation, "verify_testbench", lambda *a, **k: next(seq))
    monkeypatch.setattr(
        dv_mutation, "generate_mutants", lambda _rtl: [("m0", "a"), ("m1", "b"), ("m2", "c")]
    )
    r = dv_mutation.mutation_test(RTL[0][1], TB, workers=1)
    assert r["killed"] == 1 and r["total"] == 1 and r["kill_rate"] == 1.0
    assert r["tool_errors"] == 2


def test_first_killing_mutant_skips_outages(monkeypatch):
    seq = iter([_outage(), {"ok": False, "reason": "sim_failed", "sim_pass": False}])
    monkeypatch.setattr(dv_mutation, "verify_testbench", lambda *a, **k: next(seq))
    monkeypatch.setattr(dv_mutation, "generate_mutants", lambda _rtl: [("m0", "a"), ("m1", "b")])
    r = dv_mutation.first_killing_mutant("x", TB, "dut.sv", "dut_tb.sv")
    assert r == {"killed": True, "mutant": "m1", "tried": ["m0", "m1"]}
