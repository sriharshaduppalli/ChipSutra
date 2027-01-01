"""Tests for SpecCoverageReport, Verilator failure fingerprinting, and SVA check gen."""
from __future__ import annotations

from rtlgen.coverage_report import build_coverage_report, classify_verilator_failure
from rtlgen.spec_ir import build_spec_ir_deterministic
from rtlgen.sva_gen import render_spec_checks_sv
from spec_ingest import load_spec_bundle


def test_classify_verilator_failure_fingerprints():
    w = classify_verilator_failure("%Warning-UNUSEDSIGNAL: Bits of signal are not used: 'cmd_shift_q'[7]")
    assert w["category"] == "unused_signal"

    wm = classify_verilator_failure("%Warning-WIDTHEXPAND: Operator EQ expects 8 bits")
    assert wm["category"] == "width_mismatch"

    lt = classify_verilator_failure("%Warning-LATCH: Latch inferred for signal 'foo'")
    assert lt["category"] == "latch"

    af = classify_verilator_failure("FAIL RWTR temp_reg_out=3c")
    assert af["category"] == "assertion_fail"

    pm = classify_verilator_failure("%Error-PINMISSING: Instance has pin missing")
    assert pm["category"] == "port_mismatch"


def test_coverage_report_and_sva_gen_on_spi_spec():
    spec = """# Sensor SPI Interface

MOSI master out slave in µP -> ASIC
MISO master in slave out ASIC -> µP
SCK serial clock µP -> ASIC
CSB chip select (low active) µP -> ASIC

## SPI Commands
MEAS 00000000 Measure mode
RWTR 00001000 Read and write temperature data register
STX  00001110 Activate Self test for X-channel
STY  00001111 Activate Self test for Y-channel
RDAX 00010000 Read X-channel acceleration
RDAY 00010001 Read Y-channel acceleration

## Behavior
The sensor operates as an SPI slave. The load operation must be disabled whenever CSB is low.
"""
    ir = build_spec_ir_deterministic(load_spec_bundle(spec), top_name="vti_spi_slave")
    cov = build_coverage_report(
        ir,
        graph_report={"claimed_kinds": ["spi_slave_cmd"], "deterministic_leaves": ["vti_spi_slave_spi_slave_cmd"]},
        lint_ok=True,
        sim_ok=True,
    )
    assert cov.digital_total >= 10
    assert cov.coverage_pct == 100.0
    md = cov.to_markdown()
    assert "# Coverage Report — `vti_spi_slave`" in md
    assert "verilator_sim" in md

    sva = render_spec_checks_sv(ir)
    assert "module vti_spi_slave_checks" in sva
    assert "SVA_FAIL: invalid_cmd asserted while miso_oe=1" in sva
    assert "SVA_FAIL: reload_allowed asserted while cs_n=0" in sva
