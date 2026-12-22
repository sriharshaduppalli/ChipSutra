"""Tests for bounded timeout and cancel_check in tb_llm_repair.llm_repair_class_sv."""
import asyncio

import llm_provider
from tb_llm_repair import llm_repair_class_sv


BROKEN_SV = "module tb_dut; endmodule\n"


def test_repair_aborts_on_timeout(monkeypatch):
    async def slow_stream(**_kw):
        await asyncio.sleep(5)
        yield "module tb_dut; endmodule"

    monkeypatch.setattr(llm_provider, "stream_chat", slow_stream)

    out, ok = asyncio.run(
        llm_repair_class_sv(
            provider="ollama",
            model="chipsutra-vlsi:3b",
            broken_sv=BROKEN_SV,
            issues=["syntax"],
            timeout_s=0.05,
        )
    )
    assert ok is False
    assert out == BROKEN_SV


def test_repair_aborts_on_cancel_check(monkeypatch):
    seen = {"yields": 0}

    async def chunked_stream(**kw):
        for i in range(5):
            seen["yields"] += 1
            yield f"// chunk {i}\n"
        yield "endmodule\n"

    async def cancelled():
        return True

    monkeypatch.setattr(llm_provider, "stream_chat", chunked_stream)

    out, ok = asyncio.run(
        llm_repair_class_sv(
            provider="ollama",
            model="chipsutra-vlsi:3b",
            broken_sv=BROKEN_SV,
            issues=["syntax"],
            cancel_check=cancelled,
            timeout_s=5.0,
        )
    )
    assert ok is False
    assert out == BROKEN_SV
    assert seen["yields"] == 1
