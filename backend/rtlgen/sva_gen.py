"""Companion simulation assertion/check generator derived from `SpecIR` (4-state safe)."""
from __future__ import annotations

import re
from typing import Optional

from rtlgen.spec_ir import SpecIR


def _clean(name: str, fallback: str = "dut") -> str:
    s = re.sub(r"[^a-zA-Z0-9_]", "_", name or fallback).strip("_")
    return s or fallback


def render_spec_checks_sv(ir: SpecIR, *, target_module: Optional[str] = None) -> str:
    """Emit a Verilator- and 4-state-simulator-safe `<top>_checks.sv` monitor module."""
    top = _clean(target_module or ir.module_name, "dut")
    has_spi = any(dp.kind == "spi_slave_cmd" for dp in ir.datapaths)
    clk = ir.clocks[0].name if ir.clocks else "clk"
    rst = ir.resets[0].name if ir.resets else "rst_n"

    if has_spi:
        return "\n".join([
            f"// Generated deterministically by ChipSutra sva_gen ({top}_checks).",
            f"module {top}_checks (",
            f"  input logic {clk},",
            f"  input logic {rst},",
            "  input logic cs_n,",
            "  input logic invalid_cmd,",
            "  input logic miso_oe,",
            "  input logic reload_allowed,",
            "  input logic stx_en,",
            "  input logic sty_en",
            ");",
            f"  always_ff @(posedge {clk}) begin",
            "    // Invariant 1: Invalid command must never drive MISO (stay Hi-Z).",
            f"    if ({rst} && invalid_cmd && miso_oe) begin",
            '      $error("SVA_FAIL: invalid_cmd asserted while miso_oe=1");',
            "    end",
            "    // Invariant 2: Sensor shadow reload is disabled whenever CSB is low.",
            f"    if ({rst} && !cs_n && reload_allowed) begin",
            '      $error("SVA_FAIL: reload_allowed asserted while cs_n=0");',
            "    end",
            "    // Invariant 3: Self-test flags must be low during active reset.",
            f"    if (!{rst} && (stx_en || sty_en)) begin",
            '      $error("SVA_FAIL: stx_en/sty_en high during active reset");',
            "    end",
            "  end",
            "endmodule",
            "",
        ])

    return "\n".join([
        f"// Generated deterministically by ChipSutra sva_gen ({top}_checks, 4-state safe).",
        f"module {top}_checks (",
        f"  input logic {clk},",
        f"  input logic {rst}",
        ");",
        "  logic seen_rst_q;",
        f"  always_ff @(posedge {clk} or negedge {rst}) begin",
        f"    if (!{rst}) begin",
        "      seen_rst_q <= 1'b1;",
        "    end else if (seen_rst_q !== 1'b1) begin",
        f'      $error("SVA_FAIL: {top} left reset without asserting {rst}");',
        "    end",
        "  end",
        "endmodule",
        "",
    ])
