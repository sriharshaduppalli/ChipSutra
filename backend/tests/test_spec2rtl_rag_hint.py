"""Tests for compact RAG protocol snippet injection in spec2rtl."""
from __future__ import annotations

import rag
from rtlgen.rag_hint import rag_spec2rtl_hint


def test_rag_spec2rtl_hint_returns_capped_snippet(monkeypatch):
    monkeypatch.setattr(
        rag,
        "retrieve",
        lambda q, **kw: [
            {
                "title": "AXI4-Lite Handshake",
                "source": "axi.md",
                "score": 0.9,
                "body": "Valid must remain high until ready is sampled high. " * 20,
            }
        ],
    )
    out = rag_spec2rtl_hint("axi4-lite slave register bank", protocol="axi", max_chars=200)
    assert out.startswith("PROTOCOL REFERENCE (AXI4-Lite Handshake):\n")
    body = out.split("\n", 1)[1]
    assert len(body) <= 200
    assert body.endswith("...")


def test_rag_spec2rtl_hint_strips_verified_subblocks_before_query(monkeypatch):
    seen = {}

    def fake_retrieve(q, **kw):
        seen["q"] = q
        return []

    monkeypatch.setattr(rag, "retrieve", fake_retrieve)
    out = rag_spec2rtl_hint("spi_top controller\n\nVERIFIED SUB-BLOCKS: spi_top_clk_div\nmodule spi_top_clk_div(); endmodule")
    assert out == ""
    assert "VERIFIED SUB-BLOCKS" not in seen["q"]
    assert "module spi_top_clk_div" not in seen["q"]


def test_rag_spec2rtl_hint_handles_missing_or_low_score(monkeypatch):
    monkeypatch.setattr(rag, "retrieve", lambda q, **kw: [{"title": "x", "body": "y", "score": 0.0}])
    assert rag_spec2rtl_hint("generic block") == ""

    def boom(*a, **kw):
        raise RuntimeError("index missing")

    monkeypatch.setattr(rag, "retrieve", boom)
    assert rag_spec2rtl_hint("generic block") == ""


def test_rag_spec2rtl_hint_live_knowledge_index():
    out = rag_spec2rtl_hint("AXI4-Lite slave with AWVALID AWREADY WVALID WREADY handshake", protocol="axi")
    assert out == "" or out.startswith("PROTOCOL REFERENCE (")
