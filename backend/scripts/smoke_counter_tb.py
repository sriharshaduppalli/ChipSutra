"""Smoke: generate a Verilator-friendly TB for a small counter via local Ollama.

  python scripts/smoke_counter_tb.py [path/to/counter.v]   # default: eval suite counter_en.sv
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.layout import EVAL_SUITE_DIR  # noqa: E402
from core.toolchain import MODEL_FAST, OLLAMA_LOCAL_URL  # noqa: E402

from generation_rules import rules_for_module, default_user_prompt, num_predict_for_module
from rtl_ports import extract_port_context_from_texts
from llm_provider import stream_chat

RTL = Path(sys.argv[1]) if len(sys.argv) > 1 else EVAL_SUITE_DIR / "duts" / "counter_en.sv"
COUNTER = RTL.read_text(encoding="utf-8")
DUT = re.search(r"\bmodule\s+(\w+)", COUNTER).group(1)


async def main() -> int:
    port_block = extract_port_context_from_texts([COUNTER])
    system = (
        "You are an expert VLSI verification engineer. Generate a Verilator-friendly "
        "SystemVerilog testbench (pure SV by default). Never invent ports. Output ONLY SystemVerilog.\n\n"
        + "--- Parsed RTL interfaces ---\n"
        + port_block
        + "\n\n"
        + rules_for_module("testbench", has_ports=True)
    )
    user = default_user_prompt("testbench", dut_hint=f"module {DUT}")
    user += f"\n\n--- FILE: {RTL.name} ---\n{COUNTER}\n"

    chunks: list[str] = []
    predict = num_predict_for_module("testbench")
    async for delta in stream_chat(
        "ollama",
        MODEL_FAST,
        system,
        user,
        session_id="smoke-tb",
        num_predict=predict,
    ):
        chunks.append(delta)
        print(delta, end="", flush=True)
    print("\n====CHECKS====")
    out = "".join(chunks)
    directed_cases = len(re.findall(r"(?i)test\s*case\s*\d+", out))
    checks = {
        "has_dut_inst": bool(re.search(rf"{DUT}\s+\w+", out)),
        "has_enable": "enable" in out,
        "has_count": "count" in out,
        "has_urandom": bool(re.search(r"\$urandom(_range)?", out)),
        "few_directed_cases": directed_cases <= 3,
        "directed_case_count": directed_cases,
        "line_count": out.count("\n") + 1,
        "no_data_in": "data_in" not in out,
        "no_certainly": "Certainly" not in out,
        "no_fake_put": ".put()" not in out,
        "has_dumpvars": "$dumpvars" in out or "$dumpfile" in out,
        "has_finish": "$finish" in out,
        "num_predict": predict,
    }
    print(json.dumps(checks, indent=2))
    ok = all(
        [
            checks["has_dut_inst"],
            checks["has_enable"],
            checks["has_count"],
            checks["no_data_in"],
            checks["no_certainly"],
            checks["no_fake_put"],
            checks["has_urandom"] or checks["few_directed_cases"],
        ]
    )
    print("SMOKE_OK" if ok else "SMOKE_WEAK")
    return 0 if ok else 1


if __name__ == "__main__":
    # Ensure OLLAMA_URL for llm_provider
    import os

    os.environ.setdefault("OLLAMA_URL", OLLAMA_LOCAL_URL)
    os.environ.setdefault("OLLAMA_MODEL", MODEL_FAST)
    raise SystemExit(asyncio.run(main()))
