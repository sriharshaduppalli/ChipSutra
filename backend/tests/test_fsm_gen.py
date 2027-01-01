"""Tests for deterministic explicit-width FSM generation & CDC matching (`rtlgen.fsm_gen`)."""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
MAS_DIR = BACKEND.parent / "docs" / "mas_examples"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from rtlgen.fsm_gen import (
    detect_cdc_templates,
    extract_fsm_states,
    render_fsm_rtl,
    render_fsm_tb,
)


def test_extract_and_render_spi_mode0_fsm():
    spec = (MAS_DIR / "02_ip_apb_spi_master_8.md").read_text(encoding="utf-8")
    states = extract_fsm_states(spec)
    assert [s.name for s in states] == [
        "ST_IDLE",
        "ST_ASSERT_CS",
        "ST_SHIFT_HIGH",
        "ST_SHIFT_LOW",
        "ST_DONE",
    ]
    assert states[0].transitions == ["ST_ASSERT_CS"]
    assert states[2].transitions == ["ST_DONE", "ST_SHIFT_LOW"]

    rtl = render_fsm_rtl("spi_mode0_fsm", states)
    # 5 states -> explicit 3-bit enum (no IEEE 1800 wrap-around!)
    assert "typedef enum logic [2:0]" in rtl
    assert "ST_DONE = 3'd4" in rtl
    assert "unique case (state)" in rtl

    tb = render_fsm_tb("spi_mode0_fsm", states)
    assert "module spi_mode0_fsm_tb;" in tb


def test_detect_cdc_templates_from_subsystem_and_soc():
    dma_spec = (MAS_DIR / "03_subsystem_dma_periph_subsys.md").read_text(encoding="utf-8")
    assert set(detect_cdc_templates(dma_spec)) >= {"cdc_sync_2ff", "cdc_pulse_toggle", "fifo_async_gray"}

    soc_spec = (MAS_DIR / "04_soc_mini_periph_soc_top.md").read_text(encoding="utf-8")
    assert "cdc_reset_sync" in detect_cdc_templates(soc_spec)
