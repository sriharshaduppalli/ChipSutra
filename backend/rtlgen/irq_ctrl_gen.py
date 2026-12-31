"""Deterministic APB3 interrupt-controller generator from `spec_nlp` tables.

Converts `SpecTable(kind="interrupts")` into:
  1. Synthesizable, Verilator `-Wall` clean `irq_ctrl_*` RTL with:
       - `0x00 MASK`    (RW, reset `0`)
       - `0x04 PENDING` (W1C sticky latched from `irq_src`, reset `0`)
       - `0x08 ENABLE`  (RW bit 0 global enable, reset `0`)
       - `irq_out = |(pending & mask & {N{enable[0]}})`
  2. An oracle-isolated, self-checking SystemVerilog testbench verifying each
     active IRQ bit, mask/enable gating, sticky latch, and W1C clear.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from spec_nlp import ParsedSpecDoc, SpecTable, parse_spec_doc

_IRQ_BIT_RE = re.compile(r"irq\s*\[\s*(\d+)\s*(?::\s*(\d+)\s*)?\]", re.I)
_IDENT_CLEAN_RE = re.compile(r"[^A-Za-z0-9_]")


@dataclass
class IrqSourceSpec:
    bit: int
    source: str
    event: str


def _clean_ident(raw: str, fallback: str) -> str:
    s = (raw or "").strip().strip("`").strip()
    s = _IDENT_CLEAN_RE.sub("_", s).strip("_")
    return s or fallback


def _find_col(row: Dict[str, str], keys: Tuple[str, ...]) -> str:
    for k, v in row.items():
        kl = k.lower()
        if any(tok in kl for tok in keys):
            return v
    return ""


def extract_irq_sources_from_table(table: SpecTable) -> Tuple[int, List[IrqSourceSpec]]:
    """Return `(width, active_sources)` skipping reserved / tied-zero bits."""
    max_bit = -1
    sources: List[IrqSourceSpec] = []
    for row in table.rows:
        bit_s = _find_col(row, ("bit", "irq"))
        src_s = _find_col(row, ("source", "module"))
        evt_s = _find_col(row, ("event", "desc"))
        m = _IRQ_BIT_RE.search(bit_s)
        if not m:
            continue
        hi = int(m.group(1))
        lo = int(m.group(2)) if m.group(2) is not None else hi
        if hi > max_bit:
            max_bit = hi
        if "reserved" in (src_s + " " + evt_s).lower() or hi != lo:
            continue
        sources.append(IrqSourceSpec(bit=lo, source=_clean_ident(src_s, f"src_{lo}"), event=evt_s.strip()))
    width = max(1, max_bit + 1) if max_bit >= 0 else 8
    return width, sources


def extract_irq_sources(spec_text_or_doc: str | ParsedSpecDoc) -> Tuple[int, List[IrqSourceSpec]]:
    doc = spec_text_or_doc if isinstance(spec_text_or_doc, ParsedSpecDoc) else parse_spec_doc(spec_text_or_doc)
    for tbl in doc.tables:
        if tbl.kind == "interrupts":
            w, srcs = extract_irq_sources_from_table(tbl)
            if srcs:
                return w, srcs
    return 0, []


def render_irq_ctrl_rtl(
    module_name: str,
    width: int,
    sources: List[IrqSourceSpec],
    *,
    addr_width: int = 8,
) -> str:
    """Emit synthesizable, Verilator `-Wall` clean APB3 interrupt controller RTL."""
    mod = _clean_ident(module_name, "irq_ctrl")
    n = max(1, width)
    active_mask = 0
    for s in sources:
        if 0 <= s.bit < n:
            active_mask |= (1 << s.bit)

    lines: List[str] = [
        f"// Generated deterministically by ChipSutra irq_ctrl_gen ({len(sources)} active IRQ(s), width={n}).",
        f"module {mod} (",
        "  input  logic        pclk,",
        "  input  logic        presetn,",
        "  input  logic        psel,",
        "  input  logic        penable,",
        "  input  logic        pwrite,",
        f"  input  logic [{addr_width - 1}:0]  paddr,",
        "  input  logic [31:0] pwdata,",
        "  output logic [31:0] prdata,",
        "  output logic        pready,",
        "  output logic        pslverr,",
        f"  input  logic [{n - 1}:0]  irq_src,",
        "  output logic        irq_out",
        ");",
        "",
        f"  localparam logic [{addr_width - 1}:0] ADDR_MASK    = {addr_width}'h00;",
        f"  localparam logic [{addr_width - 1}:0] ADDR_PENDING = {addr_width}'h04;",
        f"  localparam logic [{addr_width - 1}:0] ADDR_ENABLE  = {addr_width}'h08;",
        f"  localparam logic [{n - 1}:0] ACTIVE_MASK = {n}'h{active_mask:X};",
        "",
        f"  logic [{n - 1}:0] reg_mask;",
        f"  logic [{n - 1}:0] reg_pending;",
        "  logic       reg_enable;",
        "  logic       apb_write;",
        "  logic       addr_valid;",
        "",
        "  assign apb_write = psel && penable && pwrite;",
        "",
        "  always_ff @(posedge pclk) begin",
        "    if (!presetn) begin",
        f"      reg_mask    <= {n}'d0;",
        f"      reg_pending <= {n}'d0;",
        "      reg_enable  <= 1'b0;",
        "    end else begin",
        f"      logic [{n - 1}:0] next_pending;",
        "      next_pending = reg_pending;",
        "      if (apb_write) begin",
        "        case (paddr)",
        f"          ADDR_MASK:    reg_mask   <= pwdata[{n - 1}:0] & ACTIVE_MASK;",
        f"          ADDR_PENDING: next_pending = reg_pending & ~(pwdata[{n - 1}:0]);",
        "          ADDR_ENABLE:  reg_enable <= pwdata[0];",
        "          default: begin end",
        "        endcase",
        "      end",
        "      reg_pending <= (next_pending | (irq_src & ACTIVE_MASK)) & ACTIVE_MASK;",
        "    end",
        "  end",
        "",
        "  always_comb begin",
        "    prdata     = 32'd0;",
        "    addr_valid = 1'b0;",
        "    case (paddr)",
        "      ADDR_MASK: begin",
        f"        prdata[{n - 1}:0] = reg_mask;",
        "        addr_valid  = 1'b1;",
        "      end",
        "      ADDR_PENDING: begin",
        f"        prdata[{n - 1}:0] = reg_pending;",
        "        addr_valid  = 1'b1;",
        "      end",
        "      ADDR_ENABLE: begin",
        "        prdata[0]  = reg_enable;",
        "        addr_valid = 1'b1;",
        "      end",
        "      default: begin",
        "        prdata     = 32'd0;",
        "        addr_valid = 1'b0;",
        "      end",
        "    endcase",
        "    pready  = 1'b1;",
        "    pslverr = psel && penable && !addr_valid;",
        "  end",
        "",
        "  assign irq_out = reg_enable && (|(reg_pending & reg_mask));",
        "",
        "  logic _unused_ok;",
        f"  assign _unused_ok = &{{1'b0, pwdata[31:{n}]}};" if n < 32 else "  assign _unused_ok = 1'b0;",
        "endmodule",
        "",
    ]
    return "\n".join(lines)


def render_irq_ctrl_tb(
    module_name: str,
    width: int,
    sources: List[IrqSourceSpec],
    *,
    addr_width: int = 8,
) -> str:
    """Emit an oracle-isolated, self-checking APB3 IRQ controller testbench."""
    mod = _clean_ident(module_name, "irq_ctrl")
    n = max(1, width)
    active_bits = [s.bit for s in sources if 0 <= s.bit < n]
    active_mask = 0
    for b in active_bits:
        active_mask |= (1 << b)

    lines: List[str] = [
        f"// Oracle-isolated self-checking APB3 IRQ controller testbench for {mod}.",
        f"module {mod}_tb;",
        "  logic        pclk = 1'b0;",
        "  logic        presetn = 1'b0;",
        "  logic        psel = 1'b0;",
        "  logic        penable = 1'b0;",
        "  logic        pwrite = 1'b0;",
        f"  logic [{addr_width - 1}:0]  paddr = '0;",
        "  logic [31:0] pwdata = 32'd0;",
        "  logic [31:0] prdata;",
        "  logic        pready;",
        "  logic        pslverr;",
        f"  logic [{n - 1}:0]  irq_src = '0;",
        "  logic        irq_out;",
        "  int          err_cnt = 0;",
        "",
        "  always #5 pclk = ~pclk;",
        "",
        f"  {mod} dut (",
        "    .pclk(pclk), .presetn(presetn), .psel(psel), .penable(penable),",
        "    .pwrite(pwrite), .paddr(paddr), .pwdata(pwdata),",
        "    .prdata(prdata), .pready(pready), .pslverr(pslverr),",
        "    .irq_src(irq_src), .irq_out(irq_out)",
        "  );",
        "",
        f"  task automatic apb_wr(input logic [{addr_width - 1}:0] addr, input logic [31:0] data, output logic err);",
        "    begin",
        "      @(negedge pclk); psel = 1'b1; penable = 1'b0; pwrite = 1'b1; paddr = addr; pwdata = data;",
        "      @(negedge pclk); penable = 1'b1;",
        "      @(posedge pclk); #1; err = pslverr;",
        "      @(negedge pclk); psel = 1'b0; penable = 1'b0; pwrite = 1'b0;",
        "    end",
        "  endtask",
        "",
        f"  task automatic apb_rd(input logic [{addr_width - 1}:0] addr, output logic [31:0] data, output logic err);",
        "    begin",
        "      @(negedge pclk); psel = 1'b1; penable = 1'b0; pwrite = 1'b0; paddr = addr;",
        "      @(negedge pclk); penable = 1'b1;",
        "      @(posedge pclk); #1; data = prdata; err = pslverr;",
        "      @(negedge pclk); psel = 1'b0; penable = 1'b0;",
        "    end",
        "  endtask",
        "",
        "  initial begin",
        "    logic [31:0] rdata;",
        "    logic err;",
        "    repeat (3) @(posedge pclk);",
        "    @(negedge pclk); presetn = 1'b1;",
        "    @(posedge pclk); #1;",
        "    if (irq_out !== 1'b0) begin $display(\"FAIL: irq_out asserted after reset\"); err_cnt++; end",
        "",
        "    // 1) Pulse all active IRQs while masked/disabled -> irq_out stays 0",
        f"    @(negedge pclk); irq_src = {n}'h{active_mask:X};",
        "    @(posedge pclk); #1;",
        f"    @(negedge pclk); irq_src = {n}'d0;",
        "    if (irq_out !== 1'b0) begin $display(\"FAIL: irq_out fired while disabled\"); err_cnt++; end",
        f"    apb_rd({addr_width}'h04, rdata, err);",
        f"    if (err || rdata !== 32'h{active_mask:08X}) begin $display(\"FAIL: pending got=0x%08h exp=0x{active_mask:08X}\", rdata); err_cnt++; end",
        "",
        "    // 2) Enable mask + global enable -> irq_out asserts",
        f"    apb_wr({addr_width}'h00, 32'h{active_mask:08X}, err);",
        f"    apb_wr({addr_width}'h08, 32'h0000_0001, err);",
        "    #1;",
        "    if (irq_out !== 1'b1) begin $display(\"FAIL: irq_out did not assert when unmasked+enabled\"); err_cnt++; end",
        "",
        "    // 3) W1C clear all pending -> irq_out deasserts",
        f"    apb_wr({addr_width}'h04, 32'h{active_mask:08X}, err);",
        "    #1;",
        "    if (irq_out !== 1'b0) begin $display(\"FAIL: irq_out did not clear after W1C\"); err_cnt++; end",
        "",
        "    // 4) Unmapped trap check",
        f"    apb_rd({addr_width}'h10, rdata, err);",
        "    if (!err || !pready) begin $display(\"FAIL: unmapped trap failed\"); err_cnt++; end",
        "",
        "    if (err_cnt == 0) begin",
        f"      $display(\"PASS: {mod}_tb all %0d active IRQ(s) + mask/enable/W1C/trap passed\", {len(active_bits)});",
        "      $finish;",
        "    end else begin",
        f"      $fatal(1, \"FAIL: {mod}_tb had %0d error(s)\", err_cnt);",
        "    end",
        "  end",
        "endmodule",
        "",
    ]
    return "\n".join(lines)
