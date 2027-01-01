"""Tests for parallel orchestrator stages, verdict coverage recompute, debug fingerprints, and parallel leaf lint."""
from __future__ import annotations

import asyncio
import threading
import time

from agent_orchestrator import AgentBudget, run_agentic_pipeline
from rtlgen.datapath_graph import DataflowGraph


def test_parallel_leaf_lint_runs_concurrently():
    g = DataflowGraph(module_name="par_top")
    g.add_node("f1", "fifo_sync", width=8, depth=4)
    g.add_node("f2", "fifo_sync", width=8, depth=4)
    g.add_node("f3", "fifo_sync", width=8, depth=4)

    lock = threading.Lock()
    active = 0
    peak = 0

    def fake_lint(mod: str, sv: str):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return ("module " + mod in sv), ""

    res = g.lint_leaves_parallel(fake_lint, max_workers=3)
    assert len(res) == 3
    assert all(v["ok"] for v in res.values())
    assert peak >= 2


def test_orchestrator_parallel_stages_and_debug_fingerprint():
    spec = """# Custom Packet Scrambler

## Ports
| Name | Dir | Width | Description |
|---|---|---|---|
| clk | input | 1 | clock |
| rst_n | input | 1 | reset |
| pkt_in | input | 8 | input byte |
| pkt_out | output | 8 | scrambled byte |

## Behavior
On posedge clk, reset pkt_out to 0 when !rst_n, else XOR pkt_in with 8'hA5.
"""
    seen_dbg_fp = []
    started = set()

    async def spec2rtl(_s, _c):
        started.add("rtl")
        await asyncio.sleep(0.05)
        return "module custom_packet_scrambler(input logic clk, input logic rst_n, input logic [7:0] pkt_in, output logic [7:0] pkt_out); always_ff @(posedge clk) if(!rst_n) pkt_out<=0; else pkt_out<=pkt_in^8'hA5; endmodule\n"

    async def spec2tb(_s, _c, _inv):
        started.add("tb")
        await asyncio.sleep(0.05)
        return "module tb; initial $finish; endmodule\n"

    sim_calls = 0

    async def sim_fn(_rtl, _tb, _top):
        nonlocal sim_calls
        sim_calls += 1
        if sim_calls == 1:
            return {"sim_pass": False, "lint_clean": False, "stderr": "%Warning-WIDTH: Operator EQ expects 8 bits"}
        return {"sim_pass": True, "lint_clean": True}

    async def debug_fn(rtl, _tb, _top, sim_res):
        seen_dbg_fp.append(sim_res.get("failure_fingerprint"))
        return {"patched": True, "rtl": rtl}

    async def mutate_fn(_rtl, _tb, _top):
        await asyncio.sleep(0.03)
        return {"kill_rate": 1.0, "killed": 1, "total": 1}

    async def formal_fn(_rtl, _svas, _top):
        await asyncio.sleep(0.03)
        return {"ok": True}

    res = asyncio.run(
        run_agentic_pipeline(
            spec,
            rtl_llm_fn=spec2rtl,
            spec2tb_fn=spec2tb,
            sim_fn=sim_fn,
            debug_fn=debug_fn,
            mutate_fn=mutate_fn,
            formal_fn=formal_fn,
            budget=AgentBudget(max_steps=12, max_debug_rounds=1, parallel_stages=True),
        )
    )
    assert started == {"rtl", "tb"}
    assert seen_dbg_fp and seen_dbg_fp[0] and seen_dbg_fp[0]["category"] == "width_mismatch"
    assert res.sim.get("sim_pass") is True
    assert res.mutation.get("kill_rate") == 1.0
    assert isinstance(res.spec_kg.get("coverage"), dict)
