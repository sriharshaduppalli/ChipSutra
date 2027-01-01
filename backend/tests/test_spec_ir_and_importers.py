"""Tests for SpecBundle, native register importers, SpecIR, and LLM gap-fill."""
from __future__ import annotations

import json

from rtlgen.reg_importers import detect_and_import_registers, import_cmsis_svd
from rtlgen.spec_ir import build_spec_ir_deterministic
from rtlgen.spec_ir_llm import enrich_spec_ir_with_llm
from spec_ingest import _clean_pdf_text, _strip_repeated_headers_footers, load_spec_bundle


def test_pdf_text_cleanup_and_header_strip():
    pages = [
        "ACME Datasheet\nSC K CS B MO SI MI SO\nbody line 1\nFooter 2027",
        "ACME Datasheet\nbody line 2\nFooter 2027",
    ]
    stripped = _strip_repeated_headers_footers(pages)
    assert "ACME Datasheet" not in stripped[0]
    assert "Footer 2027" not in stripped[1]
    cleaned = _clean_pdf_text(stripped[0])
    assert "SCK" in cleaned and "CSB" in cleaned and "MOSI" in cleaned and "MISO" in cleaned


def test_cmsis_svd_stdlib_importer_all_bit_ranges():
    svd = b"""<?xml version="1.0" encoding="utf-8"?>
<device>
  <name>DEMO</name>
  <size>32</size>
  <peripheral>
    <name>SPI0</name>
    <baseAddress>0x40000000</baseAddress>
    <registers>
      <register>
        <name>CTRL</name>
        <addressOffset>0x00</addressOffset>
        <resetValue>0x00000005</resetValue>
        <fields>
          <field><name>EN</name><bitOffset>0</bitOffset><bitWidth>1</bitWidth><access>read-write</access></field>
          <field><name>DIV</name><lsb>1</lsb><msb>3</msb><access>read-write</access></field>
          <field><name>ERR</name><bitRange>[7:7]</bitRange><modifiedWriteValues>oneToClear</modifiedWriteValues></field>
        </fields>
      </register>
    </registers>
  </peripheral>
</device>
"""
    regs, engine = import_cmsis_svd(svd, peripheral="SPI0")
    assert engine in ("peakrdl-svd", "svd_stdlib")
    assert len(regs) == 1
    r = regs[0]
    assert r.name == "CTRL" and r.offset == 0x40000000
    fmap = {f.name: f for f in r.fields}
    assert fmap["EN"].msb == 0 and fmap["EN"].lsb == 0 and fmap["EN"].reset_value == 1
    assert fmap["DIV"].msb == 3 and fmap["DIV"].lsb == 1 and fmap["DIV"].reset_value == 2
    assert fmap["ERR"].msb == 7 and fmap["ERR"].lsb == 7 and fmap["ERR"].access == "W1C"

    auto = detect_and_import_registers(svd, filename="demo.svd")
    assert auto is not None and len(auto[0]) == 1


def test_spec_ir_llm_retry_merge_and_offline():
    spec = """# Sensor Bridge

## 1. Functional Behavior
The controller must wait 4 cycles after reset before sampling.
"""
    ir = build_spec_ir_deterministic(load_spec_bundle(spec), top_name="sensor_bridge")
    assert ir.unmapped_items

    # Offline fallback
    ir_off, rep_off = enrich_spec_ir_with_llm(ir, llm_call=None)
    assert rep_off["status"] == "skipped_offline"
    assert ir_off.summary() == ir.summary()

    # First call returns malformed JSON, second call returns valid patch
    calls = []

    def fake_llm(prompt: str) -> str:
        calls.append(prompt)
        if len(calls) == 1:
            return "not valid json {"
        assert "VALIDATION ERROR" in prompt or "JSON" in prompt
        return "```json\n" + json.dumps({
            "ports": [{"name": "sample_en", "direction": "input", "width": 1, "active_low": False, "description": "enable"}],
            "behavioral_rules": [{"id": "LLM-001", "source_section": "1. Functional Behavior", "action": "Wait 4 cycles after reset", "obligation": "must", "quote": "wait 4 cycles after reset"}],
        }) + "\n```"

    ir_enr, rep_enr = enrich_spec_ir_with_llm(ir, llm_call=fake_llm, max_retries=2)
    assert rep_enr["status"] == "ok" and rep_enr["attempts"] == 2
    assert rep_enr["added"]["ports"] == 1
    assert any(p.name == "sample_en" and p.source == "llm_gap_fill" for p in ir_enr.ports)
