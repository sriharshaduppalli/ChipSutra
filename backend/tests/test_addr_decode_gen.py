"""Tests for deterministic APB3 address-decode generation (`rtlgen.addr_decode_gen`)."""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
MAS_DIR = BACKEND.parent / "docs" / "mas_examples"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from rtlgen.addr_decode_gen import (
    extract_address_slots,
    render_apb_addr_decode_rtl,
    render_apb_addr_decode_tb,
)


def test_extract_and_render_soc_address_decode():
    spec = (MAS_DIR / "04_soc_mini_periph_soc_top.md").read_text(encoding="utf-8")
    slots = extract_address_slots(spec)
    assert len(slots) == 7
    assert slots[0].base == 0x0000_0000
    assert slots[0].end == 0x0000_0FFF
    assert slots[6].module == "dma_periph_subsys"

    rtl = render_apb_addr_decode_rtl("apb_soc_decode", slots)
    assert "module apb_soc_decode" in rtl
    assert "pslverr = penable;" in rtl
    assert "32'hDEADBEEF" in rtl

    tb = render_apb_addr_decode_tb("apb_soc_decode", slots)
    assert "$onehot0(psel_s)" in tb
    assert "PASS: apb_soc_decode_tb" in tb
