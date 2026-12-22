"""Tests for combinational spec2rtl readiness and Ollama 429 retry/busy handling."""
import asyncio
import json

import httpx
import pytest

import llm_provider
from llm_provider import OllamaBusyError
from spec_checklist import analyze_spec, spec_gate_blocks


SAT_ADD_SPEC = """# sat_add: 8-bit saturating adder

Ports:
- a: input, 8-bit
- b: input, 8-bit
- y: output, 8-bit
- sat: output, 1-bit

Requirements:
1. When a + b <= 255, y equals a + b and sat is 0.
2. When a + b > 255, y is 255 (8'hFF) and sat is 1.
3. Combinational: y and sat update immediately with a and b.
"""


def test_combinational_spec_does_not_require_clock_or_reset(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_SPEC_GATE", "1")
    a = analyze_spec(SAT_ADD_SPEC)
    assert a["combinational"] is True
    assert a["ready"] is True
    assert a["grade"] == "solid"
    assert not spec_gate_blocks(a)
    assert not any("clock" in g.lower() or "reset" in g.lower() for g in a["gaps"])


def test_sequential_spec_without_clock_or_reset_is_still_gated(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_SPEC_GATE", "1")
    a = analyze_spec("Ports:\n- d: input, 8-bit\n- q: output, 8-bit\nRegistered on rising edge.")
    assert a["combinational"] is False
    assert a["ready"] is False
    assert spec_gate_blocks(a)


def test_ollama_429_retries_then_succeeds(monkeypatch):
    monkeypatch.setenv("OLLAMA_429_RETRIES", "2")
    monkeypatch.setattr(llm_provider, "OLLAMA_URL", "http://ollama.test")
    calls = {"n": 0}

    def handler(request: httpx.Request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, text="Rate exceeded.", headers={"Retry-After": "0.01"})
        body = json.dumps({"message": {"content": "ok"}, "done": False}) + "\n" + json.dumps({"done": True}) + "\n"
        return httpx.Response(200, text=body)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        llm_provider.httpx,
        "AsyncClient",
        lambda *a, **kw: real_client(*a, transport=httpx.MockTransport(handler), **kw),
    )

    async def no_sleep(_):
        return None

    monkeypatch.setattr(llm_provider.asyncio, "sleep", no_sleep)

    async def run():
        return "".join(
            [d async for d in llm_provider.stream_chat("ollama", "chipsutra-vlsi:3b", "s", "u", num_predict=8, num_ctx=512)]
        )

    assert asyncio.run(run()) == "ok"
    assert calls["n"] == 2


def test_ollama_429_raises_busy_error_after_retries(monkeypatch):
    monkeypatch.setenv("OLLAMA_429_RETRIES", "1")
    monkeypatch.setattr(llm_provider, "OLLAMA_URL", "http://ollama.test")
    calls = {"n": 0}

    def handler(request: httpx.Request):
        calls["n"] += 1
        return httpx.Response(429, text="Rate exceeded.")

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        llm_provider.httpx,
        "AsyncClient",
        lambda *a, **kw: real_client(*a, transport=httpx.MockTransport(handler), **kw),
    )

    async def no_sleep(_):
        return None

    monkeypatch.setattr(llm_provider.asyncio, "sleep", no_sleep)

    async def run():
        return [d async for d in llm_provider.stream_chat("ollama", "chipsutra-vlsi:3b", "s", "u", num_predict=8, num_ctx=512)]

    with pytest.raises(OllamaBusyError, match="currently busy"):
        asyncio.run(run())
    assert calls["n"] == 2


def test_server_imports_time_and_handles_ollama_busy():
    import server

    assert hasattr(server.time, "perf_counter")
    msg = server._generation_error(OllamaBusyError("ChipSutra-VLSI is currently busy."))
    assert "currently busy" in msg
    assert "ref " not in msg

