"""Tests for dv_verify and llm_router."""
from __future__ import annotations

import pytest

from dv_verify import verify_testbench, verify_sv_sources, verilator_bin, verify_status_for_learning
from llm_router import resolve_model, model_3b, prewarm_status


RTL = """
module counter_rtl (
  input wire clk, input wire rst_n, input wire enable,
  output reg [3:0] count
);
  always @(posedge clk or negedge rst_n)
    if (!rst_n) count <= 0;
    else if (enable) count <= count + 1;
endmodule
"""

TB = """
`timescale 1ns / 1ps
module counter_rtl_tb;
  logic clk, rst_n, enable;
  logic [3:0] count;
  counter_rtl dut (.clk(clk), .rst_n(rst_n), .enable(enable), .count(count));
  always #5 clk = ~clk;
  initial begin
    clk = 0; rst_n = 0; enable = 0;
    #20 rst_n = 1;
    $finish;
  end
endmodule
"""


def test_verilator_bin_is_optional():
    # Just ensure API is callable; machine may or may not have verilator
    b = verilator_bin()
    assert b is None or isinstance(b, str)


def test_verify_skips_without_sources_body():
    r = verify_sv_sources([])
    assert r["ok"] is False
    assert "no_sources" in (r.get("errors") or [r.get("reason")])


def test_verify_testbench_runs_or_skips():
    r = verify_testbench([("counter_rtl.sv", RTL)], TB, tb_name="counter_rtl_tb.sv")
    assert "skipped" in r
    if r["skipped"]:
        assert r["ok"] is None
        assert r["reason"] in ("verilator_not_on_path", "toolchain_unavailable")
    else:
        assert r["engine"] == "verilator"
        assert r["ok"] in (True, False)
    learn = verify_status_for_learning(r)
    assert "verify_ok" in learn


def test_resolve_model_non_ollama_passthrough():
    r = resolve_model(provider="openai", requested_model="gpt-4o", model_tier="7b_preferred")
    assert r["model"] == "gpt-4o"
    assert r["reason"] == "non_ollama_passthrough"


def test_resolve_model_ollama_defaults(monkeypatch):
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("CHIPSUTRA_MODEL_7B", raising=False)
    monkeypatch.delenv("CHIPSUTRA_MODEL_3B", raising=False)
    # Other tests import server.py, which loads .env and leaves OLLAMA_URL in
    # os.environ; with a live Ollama that would resolve to the installed 3b tag.
    monkeypatch.delenv("OLLAMA_URL", raising=False)
    monkeypatch.setattr("llm_router._installed_names", lambda url: [])
    r = resolve_model(provider="ollama", requested_model="", model_tier="3b", ollama_url="")
    assert r["model"] == "chipsutra-vlsi:7b"
    assert "ollama" in r["provider"]


def test_resolve_prefers_7b_when_listed(monkeypatch):
    from llm_router import resolve_model

    monkeypatch.setenv("CHIPSUTRA_PREFER_7B", "true")
    monkeypatch.setattr(
        "llm_router._installed_names",
        lambda url: ["chipsutra-vlsi:3b", "chipsutra-vlsi:7b"],
    )
    r = resolve_model(
        provider="ollama",
        requested_model="chipsutra-vlsi:3b",
        model_tier="7b_preferred",
        ollama_url="http://127.0.0.1:11434",
    )
    assert r["model"] == "chipsutra-vlsi:7b"
    assert "7b" in r["reason"]


def test_resolve_honors_explicit_3b_tier(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_PREFER_7B", "true")
    monkeypatch.setattr(
        "llm_router._installed_names",
        lambda url: ["chipsutra-vlsi:3b", "chipsutra-vlsi:7b"],
    )
    r = resolve_model(
        provider="ollama",
        requested_model="chipsutra-vlsi:7b",
        model_tier="3b",
        ollama_url="http://127.0.0.1:11434",
    )
    assert r["model"] == "chipsutra-vlsi:3b"
    assert r["reason"] == "tier_3b"


def test_verilator_bin_never_returns_the_windows_shim_off_windows(monkeypatch):
    """The committed .bat shim must not be chosen on POSIX.

    It exists in the repo and shells into WSL, so on Linux it is present but not
    executable as a program:

        /usr/bin/sh: 1: exec: .../backend/tools/verilator.bat: Permission denied

    A CI job that does not install Verilator hit exactly this fallback, and the
    resulting error looked like a missing tool for several wrong diagnoses.
    """
    import os as _os

    if _os.name == "nt":
        pytest.skip("the shim is the correct answer on Windows")

    import shutil

    import dv_verify

    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.delenv("VERILATOR_ROOT", raising=False)
    resolved = dv_verify.verilator_bin()
    assert resolved is None or not resolved.lower().endswith((".bat", ".cmd")), (
        f"resolved to a Windows shim on POSIX: {resolved!r}"
    )


def test_prewarm_status_shape():
    st = prewarm_status()
    assert "attempted" in st
    assert "ok" in st


def test_sandboxed_build_uses_absolute_tool_path(monkeypatch, tmp_path):
    """A bare `verilator` does not resolve inside a Linux sandbox.

    Measured on a GitHub runner: the build died with
    `/usr/bin/sh: 1: exec: verilator: not found` and returncode 127, even though
    verilator was on PATH for the parent process. The login shell the sandbox
    spawns does not reproduce this process's PATH, so the tool must be passed as
    an absolute path.

    Scoped to POSIX: on Windows the sandboxed path goes through
    `wsl ... bash -lc`, and inside WSL `verilator` is on PATH, so the bare name
    is correct there.
    """
    import os as _os

    if _os.name == "nt":
        pytest.skip("native sandbox mode is a Linux path; Windows uses the WSL shim")

    seen = {}

    import dv_sandbox

    real = dv_sandbox.run_sandboxed

    def spy(workdir, command, **kw):
        seen["argv"] = list(command)
        return {"ok": False, "returncode": 127, "stdout": "", "stderr": "spy",
                "mode": "native", "limits": {}, "timed_out": False}

    monkeypatch.setattr(dv_sandbox, "run_sandboxed", spy)
    # Force the probe to report success, otherwise verify_sv_sources degrades to
    # sandbox="none" before ever calling the runner and the spy sees nothing.
    monkeypatch.setattr(
        dv_sandbox, "sandbox_selftest",
        lambda mode=None: {"ok": True, "mode": "native", "reason": ""},
    )
    # CI's validate job installs no Verilator, so verify_sv_sources returns
    # "verilator_not_on_path" before reaching the sandbox at all. This test is
    # about how the command is built, not about whether the tool is installed,
    # so stub resolution and assert on the argv the runner receives.
    import dv_verify as _dv

    monkeypatch.setattr(_dv, "verilator_bin", lambda: "/usr/bin/verilator")
    verify_sv_sources(
        [("dut.sv", RTL)], top_module="counter_rtl", mode="lint", sandbox="native"
    )
    monkeypatch.setattr(dv_sandbox, "run_sandboxed", real)

    argv = seen.get("argv") or []
    assert argv, "sandbox runner was not invoked"
    assert argv[0] != "verilator", (
        "the sandbox must receive an absolute tool path, not the bare name; "
        f"got {argv[0]!r}"
    )
