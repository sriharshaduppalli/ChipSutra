"""Deterministic APB3 CSR register-bank generator from parsed `spec_nlp` tables.

Converts `SpecTable(kind="registers")` into:
  1. Synthesizable, Verilator `-Wall` clean IEEE 1800 SystemVerilog (`apb_csr_*`)
     with exact `always_ff` storage, reset values, `RW` / `RO` / `WO` / `W1C` /
     `W1P` bitfield semantics, `pready=1`, and unmapped `pslverr=1`.
  2. An oracle-isolated, self-checking SystemVerilog testbench derived strictly
     from the register table (never reads the generated RTL).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from spec_nlp import ParsedSpecDoc, SpecTable, parse_spec_doc

_HEX_VAL_RE = re.compile(r"0x([0-9a-fA-F_]+)")
_SV_VAL_RE = re.compile(r"(\d+)'h([0-9a-fA-F_]+)")
_FIELD_RE = re.compile(
    r"\[(\d+)(?::(\d+))?\]\s*`?([A-Za-z_][A-Za-z0-9_]*)`?(?:\s*\(([^)]*)\))?",
)
_IDENT_CLEAN_RE = re.compile(r"[^A-Za-z0-9_]")


@dataclass
class RegFieldSpec:
    name: str
    msb: int
    lsb: int
    access: str  # RW | RO | WO | W1C | W1P
    reset: int = 0

    @property
    def width(self) -> int:
        return self.msb - self.lsb + 1

    @property
    def mask(self) -> int:
        return ((1 << self.width) - 1) << self.lsb


@dataclass
class RegisterSpec:
    offset: int
    name: str
    access: str  # register-level default
    reset: int
    fields: List[RegFieldSpec] = field(default_factory=list)

    @property
    def rw_mask(self) -> int:
        m = 0
        for f in self.fields:
            if f.access in ("RW", "WO"):
                m |= f.mask
        return m

    @property
    def w1c_mask(self) -> int:
        m = 0
        for f in self.fields:
            if f.access == "W1C":
                m |= f.mask
        return m

    @property
    def w1p_mask(self) -> int:
        m = 0
        for f in self.fields:
            if f.access == "W1P":
                m |= f.mask
        return m


def _clean_ident(raw: str, fallback: str = "reg") -> str:
    s = (raw or "").strip().strip("`").strip()
    s = _IDENT_CLEAN_RE.sub("_", s).strip("_")
    return s or fallback


def _parse_int(raw: str, default: int = 0) -> int:
    s = (raw or "").strip().strip("`")
    msv = _SV_VAL_RE.search(s)
    if msv:
        return int(msv.group(2).replace("_", ""), 16)
    mhx = _HEX_VAL_RE.search(s)
    if mhx:
        return int(mhx.group(1).replace("_", ""), 16)
    try:
        return int(s)
    except ValueError:
        return default


def _norm_access(raw: str, default: str = "RW") -> str:
    u = (raw or "").upper()
    if re.search(r"\b(?:R?W1P)\b", u):
        return "W1P"
    if re.search(r"\b(?:R?W1C)\b", u):
        return "W1C"
    if re.search(r"\bWO\b", u):
        return "WO"
    if re.search(r"\bRO\b", u):
        return "RO"
    if re.search(r"\bRW\b", u):
        return "RW"
    return default


def _find_col(row: Dict[str, str], keys: Tuple[str, ...]) -> str:
    for k, v in row.items():
        kl = k.lower()
        if any(tok in kl for tok in keys):
            return v
    return ""


def extract_registers_from_table(table: SpecTable) -> List[RegisterSpec]:
    """Convert a `SpecTable(kind='registers')` into typed `RegisterSpec` entries."""
    regs: List[RegisterSpec] = []
    by_key: Dict[Tuple[int, str], RegisterSpec] = {}
    for row in table.rows:
        off_s = _find_col(row, ("offset", "addr"))
        name_s = _find_col(row, ("name", "reg"))
        acc_s = _find_col(row, ("access", "type", "mode"))
        rst_s = _find_col(row, ("reset", "default"))
        fld_s = _find_col(row, ("bitfield", "field", "description"))
        if not off_s or not name_s:
            continue
        offset = _parse_int(off_s, -1)
        if offset < 0:
            continue
        reg_name = _clean_ident(name_s, f"REG_{offset:02X}")
        reg_acc_raw = (acc_s or "RW").upper()
        default_acc = "RO" if "RO" in reg_acc_raw and "RW" not in reg_acc_raw else _norm_access(reg_acc_raw, "RW")
        reset_val = _parse_int(rst_s, 0) & 0xFFFFFFFF

        # Split columns: support both combined `Bitfield` strings and separate `Field` + `Bits` columns.
        fields: List[RegFieldSpec] = []
        for fm in _FIELD_RE.finditer(fld_s or ""):
            hi = int(fm.group(1))
            lo = int(fm.group(2)) if fm.group(2) is not None else hi
            fname = _clean_ident(fm.group(3), "field")
            if fname.lower() in ("reserved", "rsvd"):
                continue
            note = (fm.group(4) or "").upper()
            f_acc = (
                _norm_access(note, default_acc)
                if re.search(r"\b(?:R?W1P|R?W1C|RO|WO|RW)\b", note)
                else default_acc
            )
            f_rst = (reset_val >> lo) & ((1 << (hi - lo + 1)) - 1)
            fields.append(RegFieldSpec(name=fname, msb=hi, lsb=lo, access=f_acc, reset=f_rst))

        if not fields:
            bits_s = _find_col(row, ("bits", "bit range", "pos"))
            fname_s = _find_col(row, ("field",))
            bm = re.search(r"\[\s*(\d+)\s*(?::\s*(\d+))?\s*\]", bits_s or "")
            if bm and fname_s and fname_s.strip():
                hi = int(bm.group(1))
                lo = int(bm.group(2)) if bm.group(2) is not None else hi
                fname = _clean_ident(fname_s, "field")
                if fname.lower() not in ("reserved", "rsvd"):
                    f_rst = (reset_val >> lo) & ((1 << (hi - lo + 1)) - 1)
                    fields.append(RegFieldSpec(name=fname, msb=hi, lsb=lo, access=default_acc, reset=f_rst))

        key = (offset, reg_name.upper())
        if key in by_key:
            existing = by_key[key]
            existing_names = {f.name.lower() for f in existing.fields}
            for f in fields:
                if f.name.lower() not in existing_names:
                    existing.fields.append(f)
                    existing_names.add(f.name.lower())
            continue

        if not fields:
            fields.append(RegFieldSpec(name=reg_name.lower(), msb=31, lsb=0, access=default_acc, reset=reset_val))
        spec_obj = RegisterSpec(offset=offset, name=reg_name, access=default_acc, reset=reset_val, fields=fields)
        by_key[key] = spec_obj
        regs.append(spec_obj)
    return regs


def extract_register_specs(spec_text_or_doc: str | ParsedSpecDoc) -> List[RegisterSpec]:
    """Extract registers from the first `registers` table in a spec document."""
    doc = spec_text_or_doc if isinstance(spec_text_or_doc, ParsedSpecDoc) else parse_spec_doc(spec_text_or_doc)
    for tbl in doc.tables:
        if tbl.kind == "registers":
            regs = extract_registers_from_table(tbl)
            if regs:
                return regs
    return []


def _find_field_ref(regs: List[RegisterSpec], name_substr: str) -> Optional[Tuple[RegisterSpec, RegFieldSpec]]:
    needle = name_substr.lower()
    for r in regs:
        for f in r.fields:
            if needle in f.name.lower():
                return (r, f)
    return None


def render_apb_csr_rtl(
    module_name: str,
    regs: List[RegisterSpec],
    *,
    addr_width: int = 8,
    sideband: bool = False,
) -> str:
    """Emit synthesizable, Verilator `-Wall` clean APB3 CSR bank RTL.

    When ``sideband=True``, exposes hardware-side ports so the CSR bank wires
    directly into FSM/datapath leaves:
      - ``rw_<reg>_<field>``      (output) for RW/WO fields
      - ``w1p_<reg>_<field>``     (output) single-cycle pulse for W1P fields
      - ``hw_set_<reg>_<field>``  (input)  hardware set for W1C sticky bits
      - ``hw_in_<reg>_<field>``   (input)  live read-only status/data inputs
    """
    mod = _clean_ident(module_name, "apb_csr_bank")
    ports: List[str] = [
        "  input  logic        pclk",
        "  input  logic        presetn",
        "  input  logic        psel",
        "  input  logic        penable",
        "  input  logic        pwrite",
        f"  input  logic [{addr_width - 1}:0]  paddr",
        "  input  logic [31:0] pwdata",
        "  output logic [31:0] prdata",
        "  output logic        pready",
        "  output logic        pslverr",
        "  output logic        irq_out",
    ]
    rw_outs: List[Tuple[RegisterSpec, RegFieldSpec, str]] = []
    w1p_outs: List[Tuple[RegisterSpec, RegFieldSpec, str]] = []
    w1c_ins: List[Tuple[RegisterSpec, RegFieldSpec, str]] = []
    ro_ins: List[Tuple[RegisterSpec, RegFieldSpec, str]] = []

    if sideband:
        for r in regs:
            for f in r.fields:
                wdecl = f"[{f.width - 1}:0] " if f.width > 1 else "       "
                base_n = f"{r.name.lower()}_{f.name.lower()}"
                if f.access in ("RW", "WO"):
                    pn = f"rw_{base_n}"
                    ports.append(f"  output logic {wdecl}{pn}")
                    rw_outs.append((r, f, pn))
                elif f.access == "W1P":
                    pn = f"w1p_{base_n}"
                    ports.append(f"  output logic {wdecl}{pn}")
                    w1p_outs.append((r, f, pn))
                elif f.access == "W1C":
                    pn = f"hw_set_{base_n}"
                    ports.append(f"  input  logic {wdecl}{pn}")
                    w1c_ins.append((r, f, pn))
                elif f.access == "RO":
                    pn = f"hw_in_{base_n}"
                    ports.append(f"  input  logic {wdecl}{pn}")
                    ro_ins.append((r, f, pn))

    lines: List[str] = [
        f"// Generated deterministically by ChipSutra csr_gen from spec register table.",
        f"module {mod} (",
        ",\n".join(ports),
        ");",
        "",
    ]

    for r in regs:
        lines.append(f"  localparam logic [{addr_width - 1}:0] ADDR_{r.name.upper()} = {addr_width}'h{r.offset:02X};")
    lines.append("")
    for r in regs:
        lines.append(f"  logic [31:0] reg_{r.name.lower()};")
    lines.append("")
    lines.append("  logic apb_write;")
    lines.append("  logic apb_read;")
    lines.append("  logic addr_valid;")
    lines.append("  assign apb_write = psel && penable && pwrite;")
    lines.append("  assign apb_read  = psel && !pwrite;")
    lines.append("")

    # Map RO live sideband inputs into a read-mux lookup by register name.
    ro_by_reg: Dict[str, List[Tuple[RegFieldSpec, str]]] = {}
    for r, f, pn in ro_ins:
        ro_by_reg.setdefault(r.name, []).append((f, pn))
    w1c_by_reg: Dict[str, List[Tuple[RegFieldSpec, str]]] = {}
    for r, f, pn in w1c_ins:
        w1c_by_reg.setdefault(r.name, []).append((f, pn))

    # Sequential storage with exact reset, RW, W1C (+hw_set), and W1P semantics.
    lines.append("  always_ff @(posedge pclk) begin")
    lines.append("    if (!presetn) begin")
    for r in regs:
        lines.append(f"      reg_{r.name.lower()} <= 32'h{r.reset:08X};")
    lines.append("    end else begin")
    for r in regs:
        rn = f"reg_{r.name.lower()}"
        if r.w1p_mask:
            lines.append(f"      {rn} <= {rn} & ~32'h{r.w1p_mask:08X};")
        for f, pn in w1c_by_reg.get(r.name, []):
            sl = f"{f.msb}:{f.lsb}" if f.width > 1 else f"{f.lsb}"
            lines.append(f"      if (|{pn}) {rn}[{sl}] <= {pn};")
    lines.append("      if (apb_write) begin")
    lines.append("        case (paddr)")
    for r in regs:
        rn = f"reg_{r.name.lower()}"
        rw_m = r.rw_mask
        w1c_m = r.w1c_mask
        w1p_m = r.w1p_mask
        if rw_m == 0 and w1c_m == 0 and w1p_m == 0:
            lines.append(f"          ADDR_{r.name.upper()}: begin")
            lines.append(f"            // Read-only register {r.name}: ignore writes")
            lines.append("          end")
            continue
        lines.append(f"          ADDR_{r.name.upper()}: begin")
        next_expr = rn
        if w1p_m:
            next_expr = f"({next_expr} & ~32'h{w1p_m:08X}) | (pwdata & 32'h{w1p_m:08X})"
        if rw_m:
            next_expr = f"({next_expr} & ~32'h{rw_m:08X}) | (pwdata & 32'h{rw_m:08X})"
        if w1c_m:
            next_expr = f"({next_expr} & ~(pwdata & 32'h{w1c_m:08X}))"
        lines.append(f"            {rn} <= {next_expr};")
        for f, pn in w1c_by_reg.get(r.name, []):
            sl = f"{f.msb}:{f.lsb}" if f.width > 1 else f"{f.lsb}"
            lines.append(f"            if (|{pn}) {rn}[{sl}] <= {pn};")
        lines.append("          end")
    lines.append("          default: begin")
    lines.append("            // Unmapped write trapped via pslverr")
    lines.append("          end")
    lines.append("        endcase")
    lines.append("      end")
    lines.append("    end")
    lines.append("  end")
    lines.append("")

    # Combinational read mux + pready/pslverr.
    lines.append("  always_comb begin")
    lines.append("    prdata     = 32'd0;")
    lines.append("    addr_valid = 1'b0;")
    lines.append("    case (paddr)")
    for r in regs:
        rn = f"reg_{r.name.lower()}"
        lines.append(f"      ADDR_{r.name.upper()}: begin")
        lines.append(f"        prdata     = {rn};")
        for f, pn in ro_by_reg.get(r.name, []):
            sl = f"{f.msb}:{f.lsb}" if f.width > 1 else f"{f.lsb}"
            lines.append(f"        prdata[{sl}] = {pn};")
        lines.append("        addr_valid = 1'b1;")
        lines.append("      end")
    lines.append("      default: begin")
    lines.append("        prdata     = 32'd0;")
    lines.append("        addr_valid = 1'b0;")
    lines.append("      end")
    lines.append("    endcase")
    lines.append("    pready  = 1'b1;")
    lines.append("    pslverr = psel && penable && !addr_valid;")
    lines.append("  end")
    lines.append("")

    # Sideband output assignments
    for r, f, pn in rw_outs:
        sl = f"{f.msb}:{f.lsb}" if f.width > 1 else f"{f.lsb}"
        lines.append(f"  assign {pn} = reg_{r.name.lower()}[{sl}];")
    for r, f, pn in w1p_outs:
        sl = f"{f.msb}:{f.lsb}" if f.width > 1 else f"{f.lsb}"
        lines.append(f"  assign {pn} = reg_{r.name.lower()}[{sl}];")
    if rw_outs or w1p_outs:
        lines.append("")

    # Standard interrupt gate when both done and irq_en exist.
    done_ref = _find_field_ref(regs, "done")
    en_ref = _find_field_ref(regs, "irq_en")
    if done_ref is not None and en_ref is not None:
        dr, df = done_ref
        er, ef = en_ref
        lines.append(f"  assign irq_out = reg_{dr.name.lower()}[{df.lsb}] && reg_{er.name.lower()}[{ef.lsb}];")
    else:
        lines.append("  assign irq_out = 1'b0;")
    lines.append("")
    # Keep apb_read intentionally referenced to avoid UNUSEDSIGNAL lint warnings.
    lines.append("  logic _unused_ok;")
    lines.append("  assign _unused_ok = &{1'b0, apb_read};")
    lines.append("endmodule")
    return "\n".join(lines) + "\n"


def render_apb_csr_tb(module_name: str, regs: List[RegisterSpec], *, addr_width: int = 8) -> str:
    """Emit an oracle-isolated, self-checking SV testbench from register specs only."""
    mod = _clean_ident(module_name, "apb_csr_bank")
    unmapped = max((r.offset for r in regs), default=0) + 0x10
    if unmapped >= (1 << addr_width):
        unmapped = 0xFC

    lines: List[str] = [
        f"// Oracle-isolated self-checking APB3 CSR testbench for {mod}.",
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
        "  logic        irq_out;",
        "  int          err_cnt = 0;",
        "",
        "  always #5 pclk = ~pclk;",
        "",
        f"  {mod} dut (",
        "    .pclk(pclk), .presetn(presetn), .psel(psel), .penable(penable),",
        "    .pwrite(pwrite), .paddr(paddr), .pwdata(pwdata),",
        "    .prdata(prdata), .pready(pready), .pslverr(pslverr), .irq_out(irq_out)",
        "  );",
        "",
        f"  task automatic apb_wr(input logic [{addr_width - 1}:0] addr, input logic [31:0] data, output logic err);",
        "    begin",
        "      @(negedge pclk); psel = 1'b1; penable = 1'b0; pwrite = 1'b1; paddr = addr; pwdata = data;",
        "      @(negedge pclk); penable = 1'b1;",
        "      @(posedge pclk); #1; err = pslverr;",
        "      if (!pready) begin $display(\"FAIL: pready=0 on write 0x%0h\", addr); err_cnt++; end",
        "      @(negedge pclk); psel = 1'b0; penable = 1'b0; pwrite = 1'b0;",
        "    end",
        "  endtask",
        "",
        f"  task automatic apb_rd(input logic [{addr_width - 1}:0] addr, output logic [31:0] data, output logic err);",
        "    begin",
        "      @(negedge pclk); psel = 1'b1; penable = 1'b0; pwrite = 1'b0; paddr = addr;",
        "      @(negedge pclk); penable = 1'b1;",
        "      @(posedge pclk); #1; data = prdata; err = pslverr;",
        "      if (!pready) begin $display(\"FAIL: pready=0 on read 0x%0h\", addr); err_cnt++; end",
        "      @(negedge pclk); psel = 1'b0; penable = 1'b0;",
        "    end",
        "  endtask",
        "",
        "  initial begin",
        "    logic [31:0] rdata;",
        "    logic err;",
        "    logic [31:0] exp;",
        "    repeat (3) @(posedge pclk);",
        "    @(negedge pclk); presetn = 1'b1;",
        "",
        "    // 1) Reset value sweep",
    ]
    for r in regs:
        lines.append(f"    apb_rd({addr_width}'h{r.offset:02X}, rdata, err);")
        lines.append(
            f"    if (err || rdata !== 32'h{r.reset:08X}) begin "
            f"$display(\"FAIL reset {r.name}: got=0x%08h exp=0x{r.reset:08X} err=%0b\", rdata, err); err_cnt++; end"
        )

    lines.append("")
    lines.append("    // 2) RW / RO / W1P access checks")
    for r in regs:
        if r.rw_mask:
            pat = 0xA5A5A5A5 & r.rw_mask
            if pat == 0:
                pat = r.rw_mask
            lines.append(f"    apb_wr({addr_width}'h{r.offset:02X}, 32'h{pat:08X}, err);")
            lines.append(f"    if (err) begin $display(\"FAIL wr err {r.name}\"); err_cnt++; end")
            lines.append(f"    apb_rd({addr_width}'h{r.offset:02X}, rdata, err);")
            lines.append(f"    exp = (32'h{r.reset:08X} & ~32'h{r.rw_mask:08X}) | 32'h{pat:08X};")
            lines.append(
                f"    if (err || (rdata & 32'h{r.rw_mask:08X}) !== (exp & 32'h{r.rw_mask:08X})) begin "
                f"$display(\"FAIL rw {r.name}: got=0x%08h exp=0x%08h\", rdata, exp); err_cnt++; end"
            )
        elif r.rw_mask == 0 and r.w1c_mask == 0 and r.w1p_mask == 0:
            lines.append(f"    apb_wr({addr_width}'h{r.offset:02X}, 32'hFFFF_FFFF, err);")
            lines.append(f"    apb_rd({addr_width}'h{r.offset:02X}, rdata, err);")
            lines.append(
                f"    if (err || rdata !== 32'h{r.reset:08X}) begin "
                f"$display(\"FAIL ro {r.name}: got=0x%08h exp=0x{r.reset:08X}\", rdata); err_cnt++; end"
            )
        if r.w1p_mask:
            lines.append(f"    apb_wr({addr_width}'h{r.offset:02X}, 32'h{r.w1p_mask:08X}, err);")
            lines.append(f"    @(posedge pclk);")
            lines.append(f"    apb_rd({addr_width}'h{r.offset:02X}, rdata, err);")
            lines.append(
                f"    if (err || (rdata & 32'h{r.w1p_mask:08X}) !== 32'd0) begin "
                f"$display(\"FAIL w1p self-clear {r.name}: got=0x%08h\", rdata); err_cnt++; end"
            )

    lines.extend([
        "",
        "    // 3) Unmapped offset trap check (must assert pslverr=1 and pready=1)",
        f"    apb_rd({addr_width}'h{unmapped:02X}, rdata, err);",
        "    if (!err) begin $display(\"FAIL unmapped read did not assert pslverr\"); err_cnt++; end",
        f"    apb_wr({addr_width}'h{unmapped:02X}, 32'hDEAD_BEEF, err);",
        "    if (!err) begin $display(\"FAIL unmapped write did not assert pslverr\"); err_cnt++; end",
        "",
        "    if (err_cnt == 0) begin",
        f"      $display(\"PASS: {mod}_tb all CSR checks passed\");",
        "      $finish;",
        "    end else begin",
        f"      $fatal(1, \"FAIL: {mod}_tb had %0d error(s)\", err_cnt);",
        "    end",
        "  end",
        "endmodule",
        "",
    ])
    return "\n".join(lines)
