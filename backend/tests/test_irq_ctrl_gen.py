"""Tests for deterministic APB3 IRQ-controller generation (`rtlgen.irq_ctrl_gen`)."""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
MAS_DIR = BACKEND.parent / "docs" / "mas_examples"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from rtlgen.irq_ctrl_gen import (
    extract_irq_sources,
    render_irq_ctrl_rtl,
    render_irq_ctrl_tb,
)


def test_extract_and_render_soc_irq_ctrl():
    spec = (MAS_DIR / "04_soc_mini_periph_soc_top.md").read_text(encoding="utf-8")
    width, sources = extract_irq_sources(spec)
    assert width == 8
    assert [s.bit for s in sources] == [0, 1, 2, 3]

    rtl = render_irq_ctrl_rtl("irq_ctrl_8", width, sources)
    assert "module irq_ctrl_8" in rtl
    assert "ACTIVE_MASK = 8'hF;" in rtl
    assert "assign irq_out = reg_enable && (|(reg_pending & reg_mask));" in rtl

    tb = render_irq_ctrl_tb("irq_ctrl_8", width, sources)
    assert "PASS: irq_ctrl_8_tb all %0d active IRQ(s)" in tb
