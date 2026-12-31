"""Deterministic APB3 address-decoder generator from parsed `spec_nlp` tables.

Converts `SpecTable(kind="address_map")` into:
  1. Synthesizable, Verilator `-Wall` clean IEEE 1800 SystemVerilog with
     mutually exclusive `psel_s` decode (`$onehot0`), slave response mux, and
     a default trap slave (`pready=1`, `pslverr=1`, `prdata=32'hDEAD_BEEF`).
  2. An oracle-isolated, self-checking SystemVerilog testbench sweeping every
     mapped slot's base/end addresses plus unmapped trap probes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from spec_nlp import ParsedSpecDoc, SpecTable, parse_spec_doc

_HEX_RE = re.compile(r"0x([0-9a-fA-F_]+)")
_SIZE_RE = re.compile(r"(\d+)\s*(KB|K|MB|M|B)\b", re.I)
_IDENT_CLEAN_RE = re.compile(r"[^A-Za-z0-9_]")


@dataclass
class AddressSlot:
    slot: str
    module: str
    base: int
    end: int


def _clean_ident(raw: str, fallback: str) -> str:
    s = (raw or "").strip().strip("`").strip()
    s = _IDENT_CLEAN_RE.sub("_", s).strip("_")
    return s or fallback


def _parse_hex(raw: str) -> Optional[int]:
    m = _HEX_RE.search(raw or "")
    if not m:
        return None
    return int(m.group(1).replace("_", ""), 16)


def _parse_size_bytes(raw: str) -> Optional[int]:
    m = _SIZE_RE.search(raw or "")
    if not m:
        return None
    val = int(m.group(1))
    unit = m.group(2).upper()
    if unit in ("MB", "M"):
        return val * 1024 * 1024
    if unit in ("KB", "K"):
        return val * 1024
    return val


def _find_col(row: Dict[str, str], keys: Tuple[str, ...]) -> str:
    for k, v in row.items():
        kl = k.lower()
        if any(tok in kl for tok in keys):
            return v
    return ""


def extract_address_slots_from_table(table: SpecTable) -> List[AddressSlot]:
    """Convert a `SpecTable(kind='address_map')` into typed `AddressSlot` entries."""
    slots: List[AddressSlot] = []
    for row in table.rows:
        base_s = _find_col(row, ("base", "start"))
        end_s = _find_col(row, ("end", "limit"))
        size_s = _find_col(row, ("size",))
        slot_s = _find_col(row, ("slot",))
        mod_s = _find_col(row, ("module", "block", "slave"))
        base = _parse_hex(base_s)
        if base is None:
            continue
        end = _parse_hex(end_s)
        if end is None:
            sz = _parse_size_bytes(size_s)
            if sz is None or sz <= 0:
                continue
            end = base + sz - 1
        if end < base:
            continue
        idx = len(slots)
        slots.append(
            AddressSlot(
                slot=_clean_ident(slot_s, f"S{idx}"),
                module=_clean_ident(mod_s, f"slave_{idx}"),
                base=base,
                end=end,
            )
        )
    return slots


def extract_address_slots(spec_text_or_doc: str | ParsedSpecDoc) -> List[AddressSlot]:
    """Extract address-map slots from the first `address_map` table in a spec."""
    doc = spec_text_or_doc if isinstance(spec_text_or_doc, ParsedSpecDoc) else parse_spec_doc(spec_text_or_doc)
    for tbl in doc.tables:
        if tbl.kind == "address_map":
            slots = extract_address_slots_from_table(tbl)
            if slots:
                return slots
    return []


def render_apb_addr_decode_rtl(
    module_name: str,
    slots: List[AddressSlot],
    *,
    addr_width: int = 32,
    trap_data: int = 0xDEADBEEF,
) -> str:
    """Emit synthesizable, Verilator `-Wall` clean APB3 address decoder RTL."""
    if not slots:
        raise ValueError("At least one address slot is required")
    mod = _clean_ident(module_name, "apb_addr_decode")
    n = len(slots)
    lines: List[str] = [
        f"// Generated deterministically by ChipSutra addr_decode_gen ({n} mapped slave(s)).",
        f"module {mod} (",
        "  input  logic                      psel,",
        "  input  logic                      penable,",
        f"  input  logic [{addr_width - 1}:0]               paddr,",
        "  output logic [31:0]               prdata,",
        "  output logic                      pready,",
        "  output logic                      pslverr,",
        f"  output logic [{n - 1}:0]                psel_s,",
        f"  input  logic [{n - 1}:0][31:0]          s_prdata,",
        f"  input  logic [{n - 1}:0]                s_pready,",
        f"  input  logic [{n - 1}:0]                s_pslverr",
        ");",
        "",
    ]

    for i, sl in enumerate(slots):
        if sl.base != 0:
            lines.append(f"  localparam logic [{addr_width - 1}:0] BASE_{sl.slot.upper()} = {addr_width}'h{sl.base:08X};")
        if sl.end != (1 << addr_width) - 1:
            lines.append(f"  localparam logic [{addr_width - 1}:0] END_{sl.slot.upper()}  = {addr_width}'h{sl.end:08X};")
    lines.extend([
        "",
        "  logic hit_any;",
        "",
        "  always_comb begin",
        f"    psel_s  = {n}'d0;",
        "    hit_any = 1'b0;",
        f"    prdata  = 32'h{trap_data:08X};",
        "    pready  = 1'b1;",
        "    pslverr = 1'b0;",
        "    if (psel) begin",
    ])
    for i, sl in enumerate(slots):
        kw = "if" if i == 0 else "else if"
        if sl.base == 0:
            cond = f"(paddr <= END_{sl.slot.upper()})"
        elif sl.end == (1 << addr_width) - 1:
            cond = f"(paddr >= BASE_{sl.slot.upper()})"
        else:
            cond = f"((paddr >= BASE_{sl.slot.upper()}) && (paddr <= END_{sl.slot.upper()}))"
        lines.append(f"      {kw} {cond} begin")
        lines.append(f"        psel_s[{i}] = 1'b1;")
        lines.append("        hit_any   = 1'b1;")
        lines.append(f"        prdata    = s_prdata[{i}];")
        lines.append(f"        pready    = s_pready[{i}];")
        lines.append(f"        pslverr   = s_pslverr[{i}];")
        lines.append("      end")
    lines.extend([
        "      else begin",
        "        // Default trap slave: never hang the APB bus on unmapped access",
        "        hit_any = 1'b0;",
        f"        prdata  = 32'h{trap_data:08X};",
        "        pready  = 1'b1;",
        "        pslverr = penable;",
        "      end",
        "    end",
        "  end",
        "",
        "  logic _unused_ok;",
        "  assign _unused_ok = &{1'b0, hit_any};",
        "endmodule",
        "",
    ])
    return "\n".join(lines)


def render_apb_addr_decode_tb(
    module_name: str,
    slots: List[AddressSlot],
    *,
    addr_width: int = 32,
    trap_data: int = 0xDEADBEEF,
) -> str:
    """Emit an oracle-isolated self-checking APB3 address-decode testbench."""
    mod = _clean_ident(module_name, "apb_addr_decode")
    n = len(slots)
    unmapped = max(s.end for s in slots) + 0x1000
    if unmapped >= (1 << addr_width):
        unmapped = 0xFFFF_F000

    lines: List[str] = [
        f"// Oracle-isolated self-checking APB3 address-decode testbench for {mod}.",
        f"module {mod}_tb;",
        "  logic                      psel = 1'b0;",
        "  logic                      penable = 1'b0;",
        f"  logic [{addr_width - 1}:0]               paddr = '0;",
        "  logic [31:0]               prdata;",
        "  logic                      pready;",
        "  logic                      pslverr;",
        f"  logic [{n - 1}:0]                psel_s;",
        f"  logic [{n - 1}:0][31:0]          s_prdata;",
        f"  logic [{n - 1}:0]                s_pready;",
        f"  logic [{n - 1}:0]                s_pslverr;",
        "  int                        err_cnt = 0;",
        "",
        f"  {mod} dut (",
        "    .psel(psel), .penable(penable), .paddr(paddr),",
        "    .prdata(prdata), .pready(pready), .pslverr(pslverr),",
        "    .psel_s(psel_s), .s_prdata(s_prdata), .s_pready(s_pready), .s_pslverr(s_pslverr)",
        "  );",
        "",
        f"  task automatic check_slot(input logic [{addr_width - 1}:0] addr, input int idx, input logic [31:0] exp_data);",
        "    begin",
        "      psel = 1'b1; penable = 1'b1; paddr = addr; #1;",
        "      if (!$onehot0(psel_s)) begin $display(\"FAIL: psel_s not onehot0 at 0x%08h: %b\", addr, psel_s); err_cnt++; end",
        f"      if (psel_s !== ({n}'d1 << idx)) begin $display(\"FAIL: wrong psel_s at 0x%08h: got=%b idx=%0d\", addr, psel_s, idx); err_cnt++; end",
        "      if (prdata !== exp_data || !pready || pslverr) begin",
        "        $display(\"FAIL: bad mux at 0x%08h: rdata=0x%08h exp=0x%08h pready=%0b err=%0b\", addr, prdata, exp_data, pready, pslverr);",
        "        err_cnt++;",
        "      end",
        "      psel = 1'b0; penable = 1'b0; #1;",
        "      if (psel_s !== '0) begin $display(\"FAIL: psel_s nonzero when psel=0\"); err_cnt++; end",
        "    end",
        "  endtask",
        "",
        "  initial begin",
    ]
    for i in range(n):
        lines.append(f"    s_prdata[{i}]  = 32'hA000_0000 + 32'd{i};")
        lines.append(f"    s_pready[{i}]  = 1'b1;")
        lines.append(f"    s_pslverr[{i}] = 1'b0;")
    lines.append("")
    lines.append("    // 1) Sweep base and end address of every mapped slot")
    for i, sl in enumerate(slots):
        lines.append(f"    check_slot({addr_width}'h{sl.base:08X}, {i}, 32'hA000_0000 + 32'd{i});")
        lines.append(f"    check_slot({addr_width}'h{sl.end:08X},  {i}, 32'hA000_0000 + 32'd{i});")
    lines.extend([
        "",
        "    // 2) Verify unmapped address trap slave",
        f"    psel = 1'b1; penable = 1'b1; paddr = {addr_width}'h{unmapped:08X}; #1;",
        f"    if (psel_s !== '0 || !pready || !pslverr || prdata !== 32'h{trap_data:08X}) begin",
        "      $display(\"FAIL: unmapped trap wrong: psel_s=%b pready=%0b err=%0b rdata=0x%08h\", psel_s, pready, pslverr, prdata);",
        "      err_cnt++;",
        "    end",
        "",
        "    if (err_cnt == 0) begin",
        f"      $display(\"PASS: {mod}_tb all %0d slot(s) + unmapped trap passed\", {n});",
        "      $finish;",
        "    end else begin",
        f"      $fatal(1, \"FAIL: {mod}_tb had %0d error(s)\", err_cnt);",
        "    end",
        "  end",
        "endmodule",
        "",
    ])
    return "\n".join(lines)
