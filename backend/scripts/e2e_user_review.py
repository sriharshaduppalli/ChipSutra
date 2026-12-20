"""End-user review: does a design in produce a trustworthy bench out?

Exercises the real pipeline a user hits, without needing Mongo:
  RTL in -> claim -> emit/shape -> model fill -> sandboxed build+sim
         -> mutation -> coverage -> hash-stamped evidence record -> verdict

Three input classes:
  A. known DUT (counter)    - should take the deterministic golden path
  B. unknown DUT (xor box)  - should use scaffold-fill with the live model
  C. specification only     - should refuse an invented checker (opaque spec)
                              and accept a stated one

Prints a pass/fail table at the end so the state is visible in one run.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

B = Path(__file__).resolve().parents[1]
os.environ.setdefault("OLLAMA_URL", OLLAMA_LOCAL_URL)
sys.path.insert(0, str(B))
from core.layout import EVAL_SUITE_DIR  # noqa: E402
from core.toolchain import MODEL_DEFAULT, OLLAMA_LOCAL_URL  # noqa: E402

from bench_claim import admit_tb_source, checker_is_independent
from dv_sandbox import sandbox_mode
from dv_verify import verify_testbench
from eda_tools import tool_versions
from rtl_ports import extract_modules
from tb_model_fill import ScoreboardFillError, build_fill_prompt, scoreboard_from_reply
from tb_skeleton import module_has_known_golden, render_class_sv_tb
from tb_spec_fill import (
    build_spec_fill_prompt,
    function_is_opaque,
    parse_spec_fill,
    spec_checker_claim,
)
from spec_ir import extract_spec_ir
from signoff_evidence import build_record, record_markdown, verify_record

RESULTS = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  — {detail}" if detail else ""), flush=True)
    return bool(ok)


def sim(rtl: str, tb: str, *, coverage: bool = False, rtl_name: str = "dut.sv", tb_name: str = "dut_tb.sv"):
    return verify_testbench(
        [(rtl_name, rtl)], tb, tb_name=tb_name, mode="run", coverage=coverage
    )


MUTANTS = {
    "xor->or": lambda s: s.replace("a ^ b", "a | b"),
    "xor->and": lambda s: s.replace("a ^ b", "a & b"),
    "stuck0": lambda s: s.replace("y <= a ^ b", "y <= 8'h0"),
}


def main() -> int:
    print(f"sandbox = {sandbox_mode()}  |  verilator = {(tool_versions() or {}).get('verilator')}\n")

    # ---------------- A. known DUT ----------------
    print("=== A. Known DUT: counter_en (deterministic golden path) ===")
    c_rtl = (EVAL_SUITE_DIR / "duts/counter_en.sv").read_text(encoding="utf-8")
    c_claim = admit_tb_source(c_rtl)
    c_mod = c_claim["module"]
    check("A1 claim is golden", c_claim.get("label") == "golden", str(c_claim.get("label")))
    check("A2 known-golden detector fires", module_has_known_golden(c_mod))

    t0 = time.perf_counter()
    c_tb = render_class_sv_tb(c_mod, cycles=16, seed=1)
    emit_s = time.perf_counter() - t0
    check(
        "A3 emitter produces a full layered bench",
        all(k in c_tb for k in (
            "interface ", "_generator", "_driver", "_monitor",
            "_scoreboard", "_env", "_test", "endmodule",
        )),
        f"{len(c_tb)} chars in {emit_s:.2f}s",
    )

    r = sim(c_rtl, c_tb, coverage=True, rtl_name="counter_en.sv", tb_name="counter_en_tb.sv")
    check("A4 compiles + sim PASS (sandboxed)", r.get("sim_pass") is True,
          f"sandbox={r.get('sandbox')} reason={r.get('reason')}")
    cov = r.get("coverage") or {}
    check("A5 coverage measured", bool(cov.get("count")),
          f"overall={cov.get('overall')}% points={cov.get('points')}")

    # Mutate the real source: the DUT uses `count + 4'd1`. A string that does not
    # match leaves the RTL identical, so "pass" would mean nothing.
    counter_mut = c_rtl.replace("count + 4'd1", "count + 4'd2")
    check("A6a counter mutant actually differs", counter_mut != c_rtl)
    rm = sim(counter_mut, c_tb, rtl_name="counter_en.sv", tb_name="counter_en_tb.sv")
    check("A6b checker kills a counter mutant", rm.get("sim_pass") is False,
          f"reason={rm.get('reason')}")

    rec = build_record(
        dut_name="counter_en", profile="readiness", claim_label="golden",
        simulator={"engine": "verilator", "version": (tool_versions() or {}).get("verilator")},
        tool_versions=tool_versions(), compile_ok=r.get("ok"), sim_pass=r.get("sim_pass"),
        seeds=[1], sim_log=r.get("sim_log") or "",
        mutation={"kill_rate": 1.0, "total": 1, "killed": 1, "survived": 0},
        coverage=cov or None,
    )
    gates = {g["id"]: g["status"] for g in rec["gates"]}
    check("A7 evidence record: hash verifies",
          verify_record(rec)["record_id"] == verify_record(rec)["recomputed_id"])
    check("A8 g_coverage populated", gates.get("g_coverage") == "pass", str(gates.get("g_coverage")))
    check("A9 g_tool_of_record correctly fails on Verilator",
          gates.get("g_tool_of_record") == "fail")

    # ---------------- B. unknown DUT ----------------
    print("\n=== B. Unknown DUT: unknown_box (scaffold-fill + live model) ===")
    u_rtl = (EVAL_SUITE_DIR / "negatives/unknown_box.sv").read_text(encoding="utf-8")
    u_claim = admit_tb_source(u_rtl)
    u_mod = u_claim["module"]
    check("B1 claim is unproven (honest)", u_claim.get("label") == "unproven", str(u_claim.get("label")))
    check("B2 no golden detector for this port set", not module_has_known_golden(u_mod))

    prompt = build_fill_prompt(module=u_mod, rtl=u_rtl, protocol="generic")
    check("B3 fill prompt excludes clk/rst from predict",
          "logic clk" not in prompt and "logic rst_n" not in prompt, f"{len(prompt)} chars")

    from llm_provider import stream_chat

    async def ask():
        chunks = []
        t0 = time.perf_counter()
        async for d in stream_chat(
            "ollama", MODEL_DEFAULT,
            "You are a VLSI verification engineer. Output only the two functions.",
            prompt, module="testbench", num_predict=320,
        ):
            chunks.append(d)
        return "".join(chunks), time.perf_counter() - t0

    try:
        reply, secs = asyncio.run(ask())
        check("B4 model returns a fill", len(reply) > 50, f"{len(reply)} chars in {secs:.1f}s")
        fill = scoreboard_from_reply(reply, out_name="y")
        u_tb = render_class_sv_tb(u_mod, cycles=8, seed=1, scoreboard_fill=fill)
        check("B5 fill merges, structure intact",
              "expected" in u_tb and "interface unknown_box_if" in u_tb, f"{len(u_tb)} chars")
        rb = sim(u_rtl, u_tb, rtl_name="unknown_box.sv", tb_name="unknown_box_tb.sv")
        check("B6 compiles + sim PASS", rb.get("sim_pass") is True, f"reason={rb.get('reason')}")
        killed = 0
        for label, fn in MUTANTS.items():
            rr = sim(fn(u_rtl), u_tb, rtl_name="unknown_box.sv", tb_name="unknown_box_tb.sv")
            if rr.get("sim_pass") is False:
                killed += 1
        check("B7 model checker kills mutants", killed == len(MUTANTS), f"{killed}/{len(MUTANTS)}")
        check("B8 checker_source is model_from_rtl (not independent)",
              not checker_is_independent("model_from_rtl"))
    except Exception as exc:
        check("B4-B7 scaffold fill path", False, f"{type(exc).__name__}: {exc}"[:120])

    # ---------------- C. spec input ----------------
    print("\n=== C. Spec input (requirements -> checker, no RTL shown) ===")
    spec = (EVAL_SUITE_DIR / "specs/prose_unknown.md").read_text(encoding="utf-8")
    s_claim = admit_tb_source(spec)
    ir = extract_spec_ir(spec)
    reqs = ir.get("requirements") or []
    check("C1 spec yields ports", bool((s_claim.get("module") or {}).get("ports")))
    check("C2 spec yields requirements", bool(reqs), str([r["id"] for r in reqs]))

    sp = build_spec_fill_prompt(module=s_claim["module"], requirements=reqs)
    check("C3 spec prompt hides RTL", "DUT source" not in sp, f"{len(sp)} chars")
    check("C4 opaque spec detected (proprietary function)",
          function_is_opaque(reqs, spec) is True)

    invented = (
        "function void predict(logic [31:0] key, logic [31:0] salt);\n"
        "    // REQ-1\n    expected = key ^ salt;\n  endfunction\n"
        "  function bit check(logic [31:0] digest);\n"
        "    return (digest === expected);\n  endfunction"
    )
    try:
        parse_spec_fill(invented, out_name="digest", requirements=reqs, spec_text=spec)
        check("C5 invented checker refused", False, "ACCEPTED a hallucination")
    except ScoreboardFillError:
        check("C5 invented checker refused", True)

    stated_spec = "REQ-1: y shall equal a plus b."
    good = (
        "function void predict(logic [7:0] a, logic [7:0] b);\n"
        "    // REQ-1\n    expected = a + b;\n  endfunction\n"
        "  function bit check(logic [7:0] y);\n"
        "    return (y === expected);\n  endfunction"
    )
    out = parse_spec_fill(
        good, out_name="y",
        requirements=[{"id": "REQ-1", "kind": "functional", "text": "y = a + b"}],
        spec_text=stated_spec,
    )
    cl = spec_checker_claim(out)
    check("C6 stated spec accepted with spec_derived provenance",
          cl["checker_source"] == "spec_derived" and checker_is_independent("spec_derived"),
          f"mapped={out['requirements_mapped']}")

    # ---------------- report ----------------
    print("\n" + "=" * 62)
    failed = [n for n, ok, _ in RESULTS if not ok]
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} end-user checks passed")
    if failed:
        print("FAILED: " + ", ".join(failed))
    print("=" * 62)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
