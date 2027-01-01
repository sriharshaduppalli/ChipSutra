"""Typed Dataflow / Architecture IR Graph (`nodes` + `edges`) -> SystemVerilog RTL.

Pure-Python intermediate representation bridging arbitrary user specifications
and tool-verified SystemVerilog across DG-1 through DG-4:
  - DG-1: `DataflowNode` & `DataflowEdge` with bit-widths, clock domains, ops,
    `validate()` (unknown refs, width mismatches, undriven outputs, unsync CDC),
    and deterministic `render_sv()` (0 LLM tokens).
  - DG-2: First-class leaf node kinds unifying M1-M5 and common datapath blocks:
    `csr_bank`, `addr_decode`, `irq_ctrl`, `fsm`, `fifo_sync`, `fifo_async_gray`,
    `skid_buf`, `shift_reg`, `lfsr`.
  - DG-3: `insert_cdc_synchronizers()` automatically inserts `cdc_2ff`,
    `cdc_pulse_toggle`, or `fifo_async_gray` on any edge where `src.clock != dst.clock`.
  - DG-4: Hybrid `custom_op` node synthesis via `build_custom_op_prompt()` and
    `synthesize_custom_op()`, sending only a node's boundary edges + linked
    `REQ-NNN` clause to an LLM and plugging the lint-clean leaf into the hierarchy.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

_IDENT_CLEAN_RE = re.compile(r"[^A-Za-z0-9_]")
_CODE_FENCE_RE = re.compile(r"```(?:systemverilog|verilog|sv)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)

_PRIMITIVE_KINDS = {
    "input",
    "output",
    "const",
    "op_and",
    "op_or",
    "op_xor",
    "op_not",
    "mux2",
    "reg",
    "counter",
    "cdc_2ff",
    "cdc_pulse_toggle",
}

_LEAF_KINDS = {
    "csr_bank",
    "addr_decode",
    "irq_ctrl",
    "fsm",
    "fifo_sync",
    "fifo_async_gray",
    "skid_buf",
    "shift_reg",
    "lfsr",
    "crc32_eth",
    "gearbox_down",
    "gearbox_up",
    "rst_sync",
    "mdio_master",
    "rgmii_ddr_shim",
    "spi_slave_cmd",
    "custom_op",
}

_SUPPORTED_KINDS = _PRIMITIVE_KINDS | _LEAF_KINDS


def _clean_ident(raw: str, fallback: str = "sig") -> str:
    s = (raw or "").strip().strip("`")
    s = _IDENT_CLEAN_RE.sub("_", s).strip("_")
    return s or fallback


def _width_decl(width: int) -> str:
    return f"[{width - 1}:0] " if width > 1 else ""


def _extract_sv_block(raw: str) -> str:
    m = _CODE_FENCE_RE.search(raw or "")
    text = m.group(1) if m else (raw or "")
    text = text.strip()
    return f"{text}\n" if text else ""


_ASYNC_FF_RE = re.compile(
    r"(always_ff\s*@\s*\(\s*posedge\s+[A-Za-z_][A-Za-z0-9_]*)\s+or\s+(?:negedge|posedge)\s+[A-Za-z_][A-Za-z0-9_]*(\s*\))"
)


def normalize_sync_reset(sv: str) -> str:
    """Convert async-reset sensitivity lists to synchronous `posedge clk` for graph consistency."""
    return _ASYNC_FF_RE.sub(r"\1\2", sv or "")


def _is_cdc_safe_dst(kind: str) -> bool:
    return kind.startswith("cdc_") or kind == "fifo_async_gray"


# ---------------------------------------------------------------------------
# Built-in deterministic leaf RTL generators (DG-2)
# ---------------------------------------------------------------------------

def render_fifo_sync_sv(module_name: str, *, width: int = 8, depth: int = 8) -> str:
    """Emit synthesizable, Verilator `-Wall` clean synchronous FIFO."""
    mod = _clean_ident(module_name, "fifo_sync")
    w = max(1, int(width))
    d = max(2, int(depth))
    aw = max(1, (d - 1).bit_length())
    pw = aw + 1
    d_lit = f"{pw}'d{d}"
    return "\n".join([
        f"// Generated deterministically by ChipSutra datapath_graph (fifo_sync {d}x{w}).",
        f"module {mod} (",
        "  input  logic             clk,",
        "  input  logic             rst_n,",
        "  input  logic             wr_en,",
        f"  input  logic {_width_decl(w)}wr_data,",
        "  input  logic             rd_en,",
        f"  output logic {_width_decl(w)}rd_data,",
        "  output logic             full,",
        "  output logic             empty",
        ");",
        f"  logic {_width_decl(w)}mem [0:{d - 1}];",
        f"  logic [{aw - 1}:0] wr_ptr, rd_ptr;",
        f"  logic [{pw - 1}:0] count;",
        "",
        f"  assign full  = (count == {d_lit});",
        f"  assign empty = (count == {pw}'d0);",
        "  assign rd_data = mem[rd_ptr];",
        "",
        "  wire do_wr = wr_en && !full;",
        "  wire do_rd = rd_en && !empty;",
        "",
        "  always_ff @(posedge clk) begin",
        "    if (!rst_n) begin",
        f"      wr_ptr <= {aw}'d0;",
        f"      rd_ptr <= {aw}'d0;",
        f"      count  <= {pw}'d0;",
        "    end else begin",
        "      if (do_wr) begin",
        "        mem[wr_ptr] <= wr_data;",
        f"        wr_ptr <= (wr_ptr == {aw}'d{d - 1}) ? {aw}'d0 : wr_ptr + {aw}'d1;",
        "      end",
        "      if (do_rd) begin",
        f"        rd_ptr <= (rd_ptr == {aw}'d{d - 1}) ? {aw}'d0 : rd_ptr + {aw}'d1;",
        "      end",
        "      case ({do_wr, do_rd})",
        f"        2'b10: count <= count + {pw}'d1;",
        f"        2'b01: count <= count - {pw}'d1;",
        "        default: count <= count;",
        "      endcase",
        "    end",
        "  end",
        "endmodule",
        "",
    ])


def render_fifo_async_gray_sv(module_name: str, *, width: int = 8, depth: int = 4) -> str:
    """Emit synthesizable, Verilator `-Wall` clean Gray-coded async FIFO (power-of-2 depth)."""
    mod = _clean_ident(module_name, "fifo_async_gray")
    w = max(1, int(width))
    # Round up to power of 2 >= 4
    d = 4
    while d < max(4, int(depth)):
        d <<= 1
    aw = (d - 1).bit_length()
    pw = aw + 1
    return "\n".join([
        f"// Generated deterministically by ChipSutra datapath_graph (fifo_async_gray {d}x{w}).",
        f"module {mod} (",
        "  input  logic             wr_clk,",
        "  input  logic             wr_rst_n,",
        "  input  logic             wr_en,",
        f"  input  logic {_width_decl(w)}wr_data,",
        "  output logic             full,",
        "  input  logic             rd_clk,",
        "  input  logic             rd_rst_n,",
        "  input  logic             rd_en,",
        f"  output logic {_width_decl(w)}rd_data,",
        "  output logic             empty",
        ");",
        f"  logic {_width_decl(w)}mem [0:{d - 1}];",
        f"  logic [{pw - 1}:0] wr_bin, wr_gray, rd_gray_sync1, rd_gray_sync2;",
        f"  logic [{pw - 1}:0] rd_bin, rd_gray, wr_gray_sync1, wr_gray_sync2;",
        "",
        f"  wire [{pw - 1}:0] wr_bin_next  = wr_bin + {{ {aw}'d0, (wr_en && !full) }};",
        f"  wire [{pw - 1}:0] wr_gray_next = (wr_bin_next >> 1) ^ wr_bin_next;",
        f"  wire [{pw - 1}:0] rd_bin_next  = rd_bin + {{ {aw}'d0, (rd_en && !empty) }};",
        f"  wire [{pw - 1}:0] rd_gray_next = (rd_bin_next >> 1) ^ rd_bin_next;",
        "",
        f"  assign full    = (wr_gray == {{~rd_gray_sync2[{pw - 1}:{pw - 2}], rd_gray_sync2[{pw - 3}:0]}});",
        "  assign empty   = (rd_gray == wr_gray_sync2);",
        f"  assign rd_data = mem[rd_bin[{aw - 1}:0]];",
        "",
        "  always_ff @(posedge wr_clk) begin",
        "    if (!wr_rst_n) begin",
        f"      wr_bin <= {pw}'d0; wr_gray <= {pw}'d0;",
        f"      rd_gray_sync1 <= {pw}'d0; rd_gray_sync2 <= {pw}'d0;",
        "    end else begin",
        f"      if (wr_en && !full) mem[wr_bin[{aw - 1}:0]] <= wr_data;",
        "      wr_bin <= wr_bin_next;",
        "      wr_gray <= wr_gray_next;",
        "      rd_gray_sync1 <= rd_gray;",
        "      rd_gray_sync2 <= rd_gray_sync1;",
        "    end",
        "  end",
        "",
        "  always_ff @(posedge rd_clk) begin",
        "    if (!rd_rst_n) begin",
        f"      rd_bin <= {pw}'d0; rd_gray <= {pw}'d0;",
        f"      wr_gray_sync1 <= {pw}'d0; wr_gray_sync2 <= {pw}'d0;",
        "    end else begin",
        "      rd_bin <= rd_bin_next;",
        "      rd_gray <= rd_gray_next;",
        "      wr_gray_sync1 <= wr_gray;",
        "      wr_gray_sync2 <= wr_gray_sync1;",
        "    end",
        "  end",
        "endmodule",
        "",
    ])


def render_skid_buf_sv(module_name: str, *, width: int = 32) -> str:
    """Emit synthesizable, Verilator `-Wall` clean AXI4-Stream 2-entry skid buffer."""
    mod = _clean_ident(module_name, "skid_buf")
    w = max(1, int(width))
    return "\n".join([
        f"// Generated deterministically by ChipSutra datapath_graph (skid_buf width={w}).",
        f"module {mod} (",
        "  input  logic             clk,",
        "  input  logic             rst_n,",
        "  input  logic             s_tvalid,",
        "  output logic             s_tready,",
        f"  input  logic {_width_decl(w)}s_tdata,",
        "  output logic             m_tvalid,",
        "  input  logic             m_tready,",
        f"  output logic {_width_decl(w)}m_tdata",
        ");",
        "  logic             main_valid, skid_valid;",
        f"  logic {_width_decl(w)}main_data, skid_data;",
        "",
        "  assign m_tvalid = main_valid;",
        "  assign m_tdata  = main_data;",
        "  assign s_tready = !skid_valid;",
        "",
        "  always_ff @(posedge clk) begin",
        "    if (!rst_n) begin",
        "      main_valid <= 1'b0;",
        "      skid_valid <= 1'b0;",
        f"      main_data  <= {w}'d0;",
        f"      skid_data  <= {w}'d0;",
        "    end else begin",
        "      if (skid_valid) begin",
        "        if (m_tready) begin",
        "          main_data  <= skid_data;",
        "          main_valid <= 1'b1;",
        "          skid_valid <= 1'b0;",
        "        end",
        "      end else if (main_valid) begin",
        "        if (m_tready) begin",
        "          main_valid <= s_tvalid;",
        "          if (s_tvalid) main_data <= s_tdata;",
        "        end else if (s_tvalid) begin",
        "          skid_valid <= 1'b1;",
        "          skid_data  <= s_tdata;",
        "        end",
        "      end else if (s_tvalid) begin",
        "        main_valid <= 1'b1;",
        "        main_data  <= s_tdata;",
        "      end",
        "    end",
        "  end",
        "endmodule",
        "",
    ])


def render_shift_reg_sv(module_name: str, *, width: int = 8, direction: str = "left") -> str:
    """Emit synthesizable, Verilator `-Wall` clean PISO/SIPO shift register."""
    mod = _clean_ident(module_name, "shift_reg")
    w = max(2, int(width))
    is_left = (direction or "left").lower() != "right"
    shift_expr = f"{{q[{w - 2}:0], ser_in}}" if is_left else f"{{ser_in, q[{w - 1}:1]}}"
    ser_out_expr = f"q[{w - 1}]" if is_left else "q[0]"
    return "\n".join([
        f"// Generated deterministically by ChipSutra datapath_graph (shift_reg width={w}, dir={'left' if is_left else 'right'}).",
        f"module {mod} (",
        "  input  logic             clk,",
        "  input  logic             rst_n,",
        "  input  logic             load,",
        "  input  logic             shift_en,",
        "  input  logic             ser_in,",
        f"  input  logic {_width_decl(w)}par_in,",
        f"  output logic {_width_decl(w)}q,",
        "  output logic             ser_out",
        ");",
        f"  assign ser_out = {ser_out_expr};",
        "  always_ff @(posedge clk) begin",
        f"    if (!rst_n) q <= {w}'d0;",
        "    else if (load) q <= par_in;",
        f"    else if (shift_en) q <= {shift_expr};",
        "  end",
        "endmodule",
        "",
    ])


def render_lfsr_sv(
    module_name: str,
    *,
    width: int = 8,
    taps: Optional[List[int]] = None,
    seed: int = 1,
) -> str:
    """Emit synthesizable, Verilator `-Wall` clean Fibonacci LFSR."""
    mod = _clean_ident(module_name, "lfsr")
    w = max(2, int(width))
    if not taps:
        default_taps = {
            4: [3, 2],
            8: [7, 5, 4, 3],
            15: [14, 13],
            16: [15, 13, 12, 10],
            32: [31, 21, 1, 0],
        }
        taps = default_taps.get(w, [w - 1, max(0, w - 2)])
    tap_expr = " ^ ".join(f"q[{t}]" for t in taps if 0 <= t < w) or f"q[{w - 1}]"
    seed_val = max(1, int(seed)) & ((1 << w) - 1)
    return "\n".join([
        f"// Generated deterministically by ChipSutra datapath_graph (lfsr width={w}, taps={taps}).",
        f"module {mod} (",
        "  input  logic             clk,",
        "  input  logic             rst_n,",
        "  input  logic             en,",
        f"  output logic {_width_decl(w)}q",
        ");",
        f"  wire feedback = {tap_expr};",
        "  always_ff @(posedge clk) begin",
        f"    if (!rst_n) q <= {w}'d{seed_val};",
        f"    else if (en) q <= {{q[{w - 2}:0], feedback}};",
        "  end",
        "endmodule",
        "",
    ])


def _render_leaf_sv(node: "DataflowNode") -> Optional[str]:
    """Dispatch a DG-2/DG-4 leaf node to its deterministic or synthesized SV renderer."""
    mod = _clean_ident(node.attrs.get("module_name") or node.id, node.id)
    k = node.kind
    if k == "csr_bank":
        from rtlgen.csr_gen import render_apb_csr_rtl
        return render_apb_csr_rtl(
            mod,
            node.attrs.get("regs", []),
            addr_width=int(node.attrs.get("addr_width", 8)),
            sideband=bool(node.attrs.get("sideband", False)),
        )
    if k == "addr_decode":
        from rtlgen.addr_decode_gen import render_apb_addr_decode_rtl
        return render_apb_addr_decode_rtl(
            mod,
            node.attrs.get("slots", []),
            addr_width=int(node.attrs.get("addr_width", 32)),
            trap_data=int(node.attrs.get("trap_data", 0xDEADBEEF)),
        )
    if k == "irq_ctrl":
        from rtlgen.irq_ctrl_gen import render_irq_ctrl_rtl
        return render_irq_ctrl_rtl(
            mod,
            int(node.attrs.get("irq_width", node.width)),
            node.attrs.get("sources", []),
            addr_width=int(node.attrs.get("addr_width", 8)),
        )
    if k == "fsm":
        from rtlgen.fsm_gen import render_fsm_rtl
        return render_fsm_rtl(mod, node.attrs.get("states", []))
    if k == "fifo_sync":
        return render_fifo_sync_sv(mod, width=node.width, depth=int(node.attrs.get("depth", 8)))
    if k == "fifo_async_gray":
        return render_fifo_async_gray_sv(mod, width=node.width, depth=int(node.attrs.get("depth", 4)))
    if k == "skid_buf":
        return render_skid_buf_sv(mod, width=node.width)
    if k == "shift_reg":
        return render_shift_reg_sv(mod, width=node.width, direction=str(node.attrs.get("direction", "left")))
    if k == "lfsr":
        return render_lfsr_sv(
            mod,
            width=node.width,
            taps=node.attrs.get("taps"),
            seed=int(node.attrs.get("seed", 1)),
        )
    if k == "crc32_eth":
        return render_crc32_eth_sv(mod)
    if k == "gearbox_down":
        return render_gearbox_down_sv(mod, in_width=int(node.attrs.get("in_width", 32)), out_width=int(node.attrs.get("out_width", 8)))
    if k == "gearbox_up":
        return render_gearbox_up_sv(mod, in_width=int(node.attrs.get("in_width", 8)), out_width=int(node.attrs.get("out_width", 32)))
    if k == "rst_sync":
        return render_rst_sync_sv(mod, stages=int(node.attrs.get("stages", 2)))
    if k == "mdio_master":
        return render_mdio_master_sv(mod, clk_div=int(node.attrs.get("clk_div", 25)))
    if k == "rgmii_ddr_shim":
        return render_rgmii_ddr_shim_sv(mod)
    if k == "spi_slave_cmd":
        return render_spi_slave_cmd_sv(
            mod,
            commands=node.attrs.get("commands"),
            timing_params=node.attrs.get("timing_params"),
        )
    if k == "custom_op":
        sv = node.attrs.get("sv")
        return str(sv) if sv else None
    return None


def render_crc32_eth_sv(module_name: str) -> str:
    """Emit IEEE 802.3 byte-wise CRC-32 engine (reflected poly 32'hEDB88320)."""
    mod = _clean_ident(module_name, "crc32_eth")
    return "\n".join([
        "// Generated deterministically by ChipSutra datapath_graph (IEEE 802.3 CRC-32).",
        f"module {mod} (",
        "  input  logic        clk,",
        "  input  logic        rst_n,",
        "  input  logic        init,",
        "  input  logic        en,",
        "  input  logic [7:0]  data_in,",
        "  output logic [31:0] crc_out,",
        "  output logic        crc_ok",
        ");",
        "  logic [31:0] crc_q, crc_next;",
        "",
        "  always_comb begin",
        "    crc_next = crc_q;",
        "    for (int i = 0; i < 8; i++) begin",
        "      if (crc_next[0] ^ data_in[i]) crc_next = (crc_next >> 1) ^ 32'hEDB88320;",
        "      else                          crc_next = (crc_next >> 1);",
        "    end",
        "  end",
        "",
        "  always_ff @(posedge clk) begin",
        "    if (!rst_n || init) crc_q <= 32'hFFFFFFFF;",
        "    else if (en)        crc_q <= crc_next;",
        "  end",
        "",
        "  assign crc_out = ~crc_q;",
        "  assign crc_ok  = (crc_q == 32'hDEBB20E3);",
        "endmodule",
        "",
    ])


def render_gearbox_down_sv(module_name: str, *, in_width: int = 32, out_width: int = 8) -> str:
    """Emit ready/valid down-sizing gearbox (e.g. 32b -> 8b LSB-first)."""
    mod = _clean_ident(module_name, "gearbox_down")
    iw = max(2, int(in_width))
    ow = max(1, int(out_width))
    ratio = max(2, iw // ow)
    cw = max(1, (ratio - 1).bit_length())
    return "\n".join([
        f"// Generated deterministically by ChipSutra datapath_graph (gearbox_down {iw}b->{ow}b).",
        f"module {mod} (",
        "  input  logic             clk,",
        "  input  logic             rst_n,",
        "  input  logic             in_valid,",
        "  output logic             in_ready,",
        f"  input  logic [{iw - 1}:0] in_data,",
        "  output logic             out_valid,",
        "  input  logic             out_ready,",
        f"  output logic [{ow - 1}:0] out_data",
        ");",
        f"  logic [{iw - 1}:0] buf_q;",
        f"  logic [{cw - 1}:0] idx_q;",
        "  logic              active_q;",
        "",
        "  assign in_ready  = !active_q || (out_ready && (idx_q == " + f"{cw}'d{ratio - 1}));",
        "  assign out_valid = active_q;",
        f"  assign out_data  = buf_q[{ow - 1}:0];",
        "",
        "  always_ff @(posedge clk) begin",
        "    if (!rst_n) begin",
        f"      buf_q <= {iw}'d0; idx_q <= {cw}'d0; active_q <= 1'b0;",
        "    end else if (active_q && out_ready) begin",
        f"      if (idx_q == {cw}'d{ratio - 1}) begin",
        "        if (in_valid) begin",
        f"          buf_q <= in_data; idx_q <= {cw}'d0; active_q <= 1'b1;",
        "        end else begin",
        f"          idx_q <= {cw}'d0; active_q <= 1'b0;",
        "        end",
        "      end else begin",
        f"        buf_q <= buf_q >> {ow};",
        f"        idx_q <= idx_q + {cw}'d1;",
        "      end",
        "    end else if (!active_q && in_valid) begin",
        f"      buf_q <= in_data; idx_q <= {cw}'d0; active_q <= 1'b1;",
        "    end",
        "  end",
        "endmodule",
        "",
    ])


def render_gearbox_up_sv(module_name: str, *, in_width: int = 8, out_width: int = 32) -> str:
    """Emit byte-packing up-sizing gearbox (e.g. 8b -> 32b LSB-first)."""
    mod = _clean_ident(module_name, "gearbox_up")
    iw = max(1, int(in_width))
    ow = max(iw * 2, int(out_width))
    ratio = max(2, ow // iw)
    cw = max(1, (ratio - 1).bit_length())
    return "\n".join([
        f"// Generated deterministically by ChipSutra datapath_graph (gearbox_up {iw}b->{ow}b).",
        f"module {mod} (",
        "  input  logic             clk,",
        "  input  logic             rst_n,",
        "  input  logic             in_valid,",
        "  input  logic             flush,",
        f"  input  logic [{iw - 1}:0] in_data,",
        "  output logic             out_valid,",
        f"  output logic [{ow - 1}:0] out_data",
        ");",
        f"  logic [{ow - 1}:0] acc_q;",
        f"  logic [{cw - 1}:0] idx_q;",
        "",
        "  always_ff @(posedge clk) begin",
        "    if (!rst_n) begin",
        f"      acc_q <= {ow}'d0; idx_q <= {cw}'d0; out_valid <= 1'b0; out_data <= {ow}'d0;",
        "    end else begin",
        "      out_valid <= 1'b0;",
        "      if (in_valid) begin",
        f"        if (idx_q == {cw}'d{ratio - 1} || flush) begin",
        f"          out_data <= {{in_data, acc_q[{ow - 1}:{iw}]}};",
        "          out_valid <= 1'b1;",
        f"          acc_q <= {ow}'d0;",
        f"          idx_q <= {cw}'d0;",
        "        end else begin",
        f"          acc_q <= {{in_data, acc_q[{ow - 1}:{iw}]}};",
        f"          idx_q <= idx_q + {cw}'d1;",
        "        end",
        "      end else if (flush && idx_q != 0) begin",
        "        out_data <= acc_q;",
        "        out_valid <= 1'b1;",
        f"        acc_q <= {ow}'d0;",
        f"        idx_q <= {cw}'d0;",
        "      end",
        "    end",
        "  end",
        "endmodule",
        "",
    ])


def render_rst_sync_sv(module_name: str, *, stages: int = 2) -> str:
    """Emit async-assert, sync-deassert reset synchronizer."""
    mod = _clean_ident(module_name, "rst_sync")
    st = max(2, int(stages))
    return "\n".join([
        f"// Generated deterministically by ChipSutra datapath_graph (rst_sync {st}-stage).",
        f"module {mod} (",
        "  input  logic clk,",
        "  input  logic rst_in_n,",
        "  input  logic scan_mode,",
        "  output logic rst_out_n",
        ");",
        f"  logic [{st - 1}:0] sync_q;",
        "  always_ff @(posedge clk or negedge rst_in_n) begin",
        f"    if (!rst_in_n) sync_q <= {st}'d0;",
        f"    else           sync_q <= {{sync_q[{st - 2}:0], 1'b1}};",
        "  end",
        f"  assign rst_out_n = scan_mode ? rst_in_n : sync_q[{st - 1}];",
        "endmodule",
        "",
    ])


def render_mdio_master_sv(module_name: str, *, clk_div: int = 25) -> str:
    """Emit Clause-22 MDIO serial master controller."""
    mod = _clean_ident(module_name, "mdio_master")
    div = max(1, int(clk_div))
    dw = max(1, div.bit_length())
    return "\n".join([
        f"// Generated deterministically by ChipSutra datapath_graph (mdio_master Clause-22, div={div}).",
        f"module {mod} (",
        "  input  logic        clk,",
        "  input  logic        rst_n,",
        "  input  logic        start,",
        "  input  logic        is_read,",
        "  input  logic [4:0]  phy_addr,",
        "  input  logic [4:0]  reg_addr,",
        "  input  logic [15:0] wdata,",
        "  output logic [15:0] rdata,",
        "  output logic        busy,",
        "  output logic        done,",
        "  output logic        mdc,",
        "  output logic        mdio_o,",
        "  output logic        mdio_oe,",
        "  input  logic        mdio_i",
        ");",
        f"  logic [{dw - 1}:0] div_q;",
        "  logic [5:0] bit_cnt_q;",
        "  logic [31:0] frame_q;",
        "  logic [15:0] rd_q;",
        "  logic mdc_q, busy_q, done_q, is_read_q;",
        "",
        "  assign mdc     = mdc_q;",
        "  assign busy    = busy_q;",
        "  assign done    = done_q;",
        "  assign rdata   = rd_q;",
        "  assign mdio_oe = busy_q && !(is_read_q && bit_cnt_q >= 6'd14);",
        "  assign mdio_o  = busy_q ? frame_q[31] : 1'b1;",
        "",
        "  always_ff @(posedge clk) begin",
        "    if (!rst_n) begin",
        f"      div_q <= {dw}'d0; bit_cnt_q <= 6'd0; frame_q <= 32'hFFFFFFFF;",
        "      rd_q <= 16'd0; mdc_q <= 1'b0; busy_q <= 1'b0; done_q <= 1'b0; is_read_q <= 1'b0;",
        "    end else begin",
        "      done_q <= 1'b0;",
        "      if (!busy_q) begin",
        "        mdc_q <= 1'b0;",
        "        if (start) begin",
        "          frame_q <= {2'b01, (is_read ? 2'b10 : 2'b01), phy_addr, reg_addr, 2'b10, wdata};",
        "          is_read_q <= is_read;",
        "          bit_cnt_q <= 6'd0;",
        f"          div_q <= {dw}'d0;",
        "          busy_q <= 1'b1;",
        "        end",
        "      end else begin",
        f"        if (div_q == {dw}'d{div - 1}) begin",
        f"          div_q <= {dw}'d0;",
        "          mdc_q <= ~mdc_q;",
        "          if (mdc_q) begin",
        "            if (is_read_q && bit_cnt_q >= 6'd16) rd_q <= {rd_q[14:0], mdio_i};",
        "            frame_q <= {frame_q[30:0], 1'b1};",
        "            if (bit_cnt_q == 6'd31) begin",
        "              busy_q <= 1'b0;",
        "              done_q <= 1'b1;",
        "            end else begin",
        "              bit_cnt_q <= bit_cnt_q + 6'd1;",
        "            end",
        "          end",
        "        end else begin",
        f"          div_q <= div_q + {dw}'d1;",
        "        end",
        "      end",
        "    end",
        "  end",
        "endmodule",
        "",
    ])


def render_rgmii_ddr_shim_sv(module_name: str) -> str:
    """Emit generic behavioral RGMII v2.0 DDR shim (ODDR/IDDR + scan_mode + in-band status)."""
    mod = _clean_ident(module_name, "rgmii_ddr_shim")
    return "\n".join([
        "// Generated deterministically by ChipSutra datapath_graph (RGMII v2.0 DDR behavioral shim).",
        f"module {mod} (",
        "  input  logic       tx_clk,",
        "  input  logic       tx_clk_90,",
        "  input  logic       tx_rst_n,",
        "  input  logic       rx_rst_n,",
        "  input  logic       scan_mode,",
        "  input  logic       scan_clk,",
        "  input  logic [7:0] tx_data,",
        "  input  logic       tx_en,",
        "  input  logic       tx_er,",
        "  output logic       rgmii_txc,",
        "  output logic [3:0] rgmii_txd,",
        "  output logic       rgmii_tx_ctl,",
        "  input  logic       rgmii_rxc,",
        "  input  logic [3:0] rgmii_rxd,",
        "  input  logic       rgmii_rx_ctl,",
        "  output logic [7:0] rx_data,",
        "  output logic       rx_dv,",
        "  output logic       rx_er,",
        "  output logic       link_up,",
        "  output logic [1:0] link_speed,",
        "  output logic       link_duplex",
        ");",
        "  wire tx_c_eff   = scan_mode ? scan_clk : tx_clk;",
        "  wire tx_c90_eff = scan_mode ? scan_clk : tx_clk_90;",
        "  wire rx_c_eff   = scan_mode ? scan_clk : rgmii_rxc;",
        "",
        "  // TX DDR launch (behavioral ODDR equivalent)",
        "  logic [3:0] txd_rise_q, txd_fall_q;",
        "  logic       txctl_rise_q, txctl_fall_q;",
        "  always_ff @(posedge tx_c_eff) begin",
        "    if (!tx_rst_n) begin",
        "      txd_rise_q <= 4'd0; txd_fall_q <= 4'd0;",
        "      txctl_rise_q <= 1'b0; txctl_fall_q <= 1'b0;",
        "    end else begin",
        "      txd_rise_q   <= tx_data[3:0];",
        "      txd_fall_q   <= tx_data[7:4];",
        "      txctl_rise_q <= tx_en;",
        "      txctl_fall_q <= tx_en ^ tx_er;",
        "    end",
        "  end",
        "  assign rgmii_txc    = tx_c90_eff;",
        "  assign rgmii_txd    = tx_c_eff ? txd_rise_q : txd_fall_q;",
        "  assign rgmii_tx_ctl = tx_c_eff ? txctl_rise_q : txctl_fall_q;",
        "",
        "  // RX DDR capture (behavioral IDDR equivalent; negedge bypassed in scan_mode)",
        "  logic [3:0] rxd_rise_q, rxd_fall_q;",
        "  logic       rxctl_rise_q, rxctl_fall_q;",
        "  always_ff @(posedge rx_c_eff) begin",
        "    if (!rx_rst_n) begin",
        "      rxd_rise_q <= 4'd0; rxctl_rise_q <= 1'b0;",
        "      rx_data <= 8'd0; rx_dv <= 1'b0; rx_er <= 1'b0;",
        "      link_up <= 1'b0; link_speed <= 2'b00; link_duplex <= 1'b0;",
        "    end else begin",
        "      rxd_rise_q   <= rgmii_rxd;",
        "      rxctl_rise_q <= rgmii_rx_ctl;",
        "      rx_data      <= {rxd_fall_q, rxd_rise_q};",
        "      rx_dv        <= rxctl_rise_q;",
        "      rx_er        <= rxctl_rise_q ^ rxctl_fall_q;",
        "      if (!rxctl_rise_q && !(rxctl_rise_q ^ rxctl_fall_q)) begin",
        "        link_up     <= rxd_rise_q[0];",
        "        link_speed  <= rxd_rise_q[2:1];",
        "        link_duplex <= rxd_rise_q[3];",
        "      end",
        "    end",
        "  end",
        "  always_ff @(negedge rx_c_eff) begin",
        "    if (!rx_rst_n) begin",
        "      rxd_fall_q <= 4'd0; rxctl_fall_q <= 1'b0;",
        "    end else begin",
        "      rxd_fall_q   <= rgmii_rxd;",
        "      rxctl_fall_q <= rgmii_rx_ctl;",
        "    end",
        "  end",
        "endmodule",
        "",
    ])


def render_spi_slave_cmd_sv(
    module_name: str,
    commands: Optional[List[Tuple[str, int]]] = None,
    timing_params: Optional[Dict[str, int]] = None,
) -> str:
    """Emit synthesizable, Verilator `-Wall` clean 4-wire Mode-0 command SPI slave.

    Implements full-duplex command + `DATA IN` / `DATA OUT` framing:
    - Samples 8-bit command and subsequent 8-bit `DATA IN` on rising edge of `sck`.
    - Shifts `DATA OUT` MSB-first on falling edge of `sck` starting immediately after bit 7.
    - Uses `miso_o` + `miso_oe` (active-high output enable) instead of internal tri-states.
    - Gates invalid/locked commands so MISO stays Hi-Z (`miso_oe == 0`) and writes are blocked.
    - Pulses `temp_wr_en`/`temp_wr_data` on `RWTR` bit 15 and `rx_data_valid`/`rx_data_out` on any valid write frame.
    """
    mod = _clean_ident(module_name, "spi_slave_cmd")
    cmds = commands or [
        ("MEAS", 0x00),
        ("RWTR", 0x08),
        ("STX", 0x0E),
        ("STY", 0x0F),
        ("RDAX", 0x10),
        ("RDAY", 0x11),
    ]
    param_lines = [f"  localparam logic [7:0] CMD_{_clean_ident(nm, 'OP').upper()} = 8'h{val & 0xFF:02X};" for nm, val in cmds]
    tparams = timing_params or {}
    timing_comment = (
        "// Spec AC timing constraints: " + ", ".join(f"{_clean_ident(tk, 'TP').upper()}={int(tv)}" for tk, tv in sorted(tparams.items()))
        if tparams
        else ""
    )
    has_rwtr = any(_clean_ident(nm, "OP").upper() == "RWTR" for nm, _ in cmds)
    has_stx = any(_clean_ident(nm, "OP").upper() == "STX" for nm, _ in cmds)
    has_sty = any(_clean_ident(nm, "OP").upper() == "STY" for nm, _ in cmds)
    has_meas = any(_clean_ident(nm, "OP").upper() == "MEAS" for nm, _ in cmds)

    valid_cases: List[str] = []
    for nm, _ in cmds:
        u = _clean_ident(nm, "OP").upper()
        if u == "RWTR":
            valid_cases.append(f"            CMD_{u}: begin valid_q <= 1'b1; tx_load_q <= {{temp_in, 8'd0}}; end")
        elif u == "RDAX":
            valid_cases.append(f"            CMD_{u}: begin valid_q <= 1'b1; tx_load_q <= {{accel_x_in, 5'd0}}; end")
        elif u == "RDAY":
            valid_cases.append(f"            CMD_{u}: begin valid_q <= 1'b1; tx_load_q <= {{accel_y_in, 5'd0}}; end")
        else:
            valid_cases.append(f"            CMD_{u}: begin valid_q <= 1'b1; end")

    st_lines: List[str] = []
    if has_meas:
        st_lines.append("      if ({cmd_shift_q, mosi} == CMD_MEAS) begin stx_en <= 1'b0; sty_en <= 1'b0; end")
    if has_stx:
        prefix = "      else if" if st_lines else "      if"
        st_lines.append(f"{prefix} ({{cmd_shift_q, mosi}} == CMD_STX) stx_en <= 1'b1;")
    if has_sty:
        prefix = "      else if" if st_lines else "      if"
        st_lines.append(f"{prefix} ({{cmd_shift_q, mosi}} == CMD_STY) sty_en <= 1'b1;")
    if not st_lines:
        st_lines.append("      stx_en <= stx_en; sty_en <= sty_en;")

    rwtr_wr_lines = (
        [
            "      if (cmd_q == CMD_RWTR) begin",
            "        temp_wr_en_q   <= ~temp_wr_en_q;",
            "        temp_wr_data_q <= {rx_shift_q, mosi};",
            "      end",
        ]
        if has_rwtr
        else []
    )

    return "\n".join([
        f"// Generated deterministically by ChipSutra datapath_graph (spi_slave_cmd, {len(cmds)} commands).",
        *([timing_comment] if timing_comment else []),
        f"module {mod} (",
        "  input  logic        rst_n,",
        "  input  logic        cs_n,",
        "  input  logic        sck,",
        "  input  logic        mosi,",
        "  input  logic        lock_ok,",
        "  output logic        miso_o,",
        "  output logic        miso_oe,",
        "  input  logic [7:0]  temp_in,",
        "  input  logic [10:0] accel_x_in,",
        "  input  logic [10:0] accel_y_in,",
        "  output logic [7:0]  cmd_out,",
        "  output logic [7:0]  rx_data_out,",
        "  output logic        rx_data_valid,",
        "  output logic        temp_wr_en,",
        "  output logic [7:0]  temp_wr_data,",
        "  output logic        stx_en,",
        "  output logic        sty_en,",
        "  output logic        reload_allowed,",
        "  output logic        invalid_cmd",
        ");",
        *param_lines,
        "",
        "  logic [4:0]  bit_cnt_q;",
        "  logic [6:0]  cmd_shift_q;",
        "  logic [6:0]  rx_shift_q;",
        "  logic [7:0]  cmd_q;",
        "  logic [7:0]  rx_data_q;",
        "  logic [7:0]  temp_wr_data_q;",
        "  logic [15:0] tx_load_q, tx_shift_q;",
        "  logic        valid_q, invalid_q, tx_active_q;",
        "  logic        rx_valid_q, temp_wr_en_q;",
        "",
        "  assign cmd_out        = cmd_q;",
        "  assign rx_data_out    = rx_data_q;",
        "  assign rx_data_valid  = rx_valid_q;",
        "  assign temp_wr_en     = temp_wr_en_q;",
        "  assign temp_wr_data   = temp_wr_data_q;",
        "  assign reload_allowed = cs_n;",
        "  assign invalid_cmd    = invalid_q & ~lock_ok;",
        "  assign miso_oe        = !cs_n && tx_active_q && valid_q;",
        "  assign miso_o         = miso_oe ? tx_shift_q[15] : 1'b0;",
        "",
        "  // Rising edge of CSB or global reset clears transaction counter and command state.",
        "  wire txn_rst_n = rst_n && !cs_n;",
        "",
        "  // Sample MOSI on rising edge of SCK (SPI Mode 0: CPOL=0, CPHA=0).",
        "  always_ff @(posedge sck or negedge txn_rst_n) begin",
        "    if (!txn_rst_n) begin",
        "      bit_cnt_q   <= 5'd0;",
        "      cmd_shift_q <= 7'd0;",
        "      rx_shift_q  <= 7'd0;",
        "      cmd_q       <= 8'd0;",
        "      tx_load_q   <= 16'd0;",
        "      valid_q     <= 1'b0;",
        "      invalid_q   <= 1'b0;",
        "    end else begin",
        "      bit_cnt_q <= bit_cnt_q + 5'd1;",
        "      if (bit_cnt_q < 5'd8) begin",
        "        cmd_shift_q <= {cmd_shift_q[5:0], mosi};",
        "        if (bit_cnt_q == 5'd7) begin",
        "          cmd_q <= {cmd_shift_q, mosi};",
        "          case ({cmd_shift_q, mosi})",
        *valid_cases,
            "            default: begin",
        "              valid_q   <= 1'b0;",
        "              invalid_q <= 1'b1;",
        "            end",
        "          endcase",
        "        end",
        "      end else if (valid_q && bit_cnt_q < 5'd16) begin",
        "        // Parallel DATA IN shifted MSB-first on MOSI immediately after command byte.",
        "        rx_shift_q <= {rx_shift_q[5:0], mosi};",
        "      end",
        "    end",
        "  end",
        "",
        "  // Captured write data and toggle CDC strobe persist across CSB rising edge until rst_n.",
        "  // DFT note: `txn_rst_n` is gated async reset; bypass with scan_mode for ASIC tape-out.",
        "  // CDC note: `temp_wr_data_q` is stable before `temp_wr_en_q` toggles (set MCP/false-path).",
        "  always_ff @(posedge sck or negedge rst_n) begin",
        "    if (!rst_n) begin",
        "      rx_data_q      <= 8'd0;",
        "      rx_valid_q     <= 1'b0;",
        "      temp_wr_data_q <= 8'd0;",
        "      temp_wr_en_q   <= 1'b0;",
        "    end else if (!cs_n && valid_q && bit_cnt_q == 5'd15) begin",
        "      rx_data_q  <= {rx_shift_q, mosi};",
        "      rx_valid_q <= 1'b1;",
        *rwtr_wr_lines,
        "    end else if (!cs_n && bit_cnt_q == 5'd0) begin",
        "      rx_valid_q <= 1'b0;",
        "    end",
        "  end",
        "",
        "  // Self-test mode registers persist across CSB transactions until MEAS or rst_n.",
        "  always_ff @(posedge sck or negedge rst_n) begin",
        "    if (!rst_n) begin",
        "      stx_en <= 1'b0;",
        "      sty_en <= 1'b0;",
        "    end else if (!cs_n && bit_cnt_q == 5'd7) begin",
        *st_lines,
        "    end",
        "  end",
        "",
        "  // Shift MISO out MSB-first on falling edge of SCK immediately after bit 7.",
        "  always_ff @(negedge sck or negedge txn_rst_n) begin",
        "    if (!txn_rst_n) begin",
        "      tx_shift_q  <= 16'd0;",
        "      tx_active_q <= 1'b0;",
        "    end else if (bit_cnt_q == 5'd8) begin",
        "      tx_shift_q  <= tx_load_q;",
        "      tx_active_q <= valid_q;",
        "    end else if (tx_active_q) begin",
        "      tx_shift_q <= {tx_shift_q[14:0], 1'b0};",
        "    end",
        "  end",
        "endmodule",
        "",
    ])


def render_spi_slave_top_sv(
    top_name: str,
    leaf_module_name: str,
    *,
    clk_name: str = "clk",
    rst_name: str = "rst_n",
) -> str:
    """Emit full top-level wrapper around `spi_slave_cmd` with CSB-high shadow reload gating."""
    mod = _clean_ident(top_name, "spi_slave_top")
    lmod = _clean_ident(leaf_module_name, "spi_slave_cmd")
    clk = _clean_ident(clk_name, "clk")
    rst = _clean_ident(rst_name, "rst_n")
    return "\n".join([
        f"// Generated deterministically by ChipSutra datapath_graph (full SPI slave top: {mod}).",
        f"module {mod} (",
        f"  input  logic        {clk},",
        f"  input  logic        {rst},",
        "  input  logic        cs_n,",
        "  input  logic        sck,",
        "  input  logic        mosi,",
        "  input  logic        lock_ok,",
        "  input  logic        sample_valid,",
        "  input  logic [7:0]  temp_sample_in,",
        "  input  logic [10:0] accel_x_sample_in,",
        "  input  logic [10:0] accel_y_sample_in,",
        "  output logic        miso_o,",
        "  output logic        miso_oe,",
        "  output logic [7:0]  cmd_out,",
        "  output logic [7:0]  rx_data_out,",
        "  output logic        rx_data_valid,",
        "  output logic [7:0]  temp_reg_out,",
        "  output logic        stx_en,",
        "  output logic        sty_en,",
        "  output logic        reload_allowed,",
        "  output logic        invalid_cmd",
        ");",
        "  logic [1:0]  cs_n_sync_q;",
        "  logic [2:0]  temp_wr_en_sync_q;",
        "  logic [7:0]  temp_shadow_q;",
        "  logic [10:0] accel_x_shadow_q;",
        "  logic [10:0] accel_y_shadow_q;",
        "  logic        temp_wr_en;",
        "  logic [7:0]  temp_wr_data;",
        "",
        "  wire cs_n_sync       = cs_n_sync_q[1];",
        "  wire temp_wr_pulse   = temp_wr_en_sync_q[1] ^ temp_wr_en_sync_q[2];",
        "  assign temp_reg_out  = temp_shadow_q;",
        "",
        f"  // 2-FF synchronizers into {clk} domain for async CSB and RWTR write strobe.",
        f"  always_ff @(posedge {clk} or negedge {rst}) begin",
        f"    if (!{rst}) begin",
        "      cs_n_sync_q       <= 2'b11;",
        "      temp_wr_en_sync_q <= 3'b000;",
        "    end else begin",
        "      cs_n_sync_q       <= {cs_n_sync_q[0], cs_n};",
        "      temp_wr_en_sync_q <= {temp_wr_en_sync_q[1:0], temp_wr_en};",
        "    end",
        "  end",
        "",
        "  // CSB-high reload gating: sensor registers freeze whenever CSB is low.",
        f"  always_ff @(posedge {clk} or negedge {rst}) begin",
        f"    if (!{rst}) begin",
        "      temp_shadow_q    <= 8'd0;",
        "      accel_x_shadow_q <= 11'd0;",
        "      accel_y_shadow_q <= 11'd0;",
        "    end else if (temp_wr_pulse) begin",
        "      temp_shadow_q <= temp_wr_data;",
        "    end else if (sample_valid && cs_n_sync) begin",
        "      temp_shadow_q    <= temp_sample_in;",
        "      accel_x_shadow_q <= accel_x_sample_in;",
        "      accel_y_shadow_q <= accel_y_sample_in;",
        "    end",
        "  end",
        "",
        f"  {lmod} u_spi_slave_cmd (",
        f"    .rst_n({rst}),",
        "    .cs_n(cs_n),",
        "    .sck(sck),",
        "    .mosi(mosi),",
        "    .lock_ok(lock_ok),",
        "    .miso_o(miso_o),",
        "    .miso_oe(miso_oe),",
        "    .temp_in(temp_shadow_q),",
        "    .accel_x_in(accel_x_shadow_q),",
        "    .accel_y_in(accel_y_shadow_q),",
        "    .cmd_out(cmd_out),",
        "    .rx_data_out(rx_data_out),",
        "    .rx_data_valid(rx_data_valid),",
        "    .temp_wr_en(temp_wr_en),",
        "    .temp_wr_data(temp_wr_data),",
        "    .stx_en(stx_en),",
        "    .sty_en(sty_en),",
        "    .reload_allowed(reload_allowed),",
        "    .invalid_cmd(invalid_cmd)",
        "  );",
        "endmodule",
        "",
    ])


def render_eth_mac_top_sv(top_name: str, leaf_ids: Dict[str, str]) -> str:
    """Emit fully wired 11-leaf Ethernet MAC top-level wrapper (Verilator `-Wall` clean)."""
    mod = _clean_ident(top_name, "eth_mac")
    m_rst = _clean_ident(leaf_ids["rst_sync"], f"{mod}_rst_sync")
    m_csr = _clean_ident(leaf_ids["csr_bank"], f"{mod}_csr_bank")
    m_txf = _clean_ident(leaf_ids["tx_fsm"], f"{mod}_tx_fsm")
    m_rxf = _clean_ident(leaf_ids["rx_fsm"], f"{mod}_rx_fsm")
    m_txfifo = _clean_ident(leaf_ids["tx_fifo"], f"{mod}_tx_fifo_async")
    m_rxfifo = _clean_ident(leaf_ids["rx_fifo"], f"{mod}_rx_fifo_async")
    m_crc = _clean_ident(leaf_ids["crc32_eth"], f"{mod}_crc32")
    m_txgb = _clean_ident(leaf_ids["gearbox_down"], f"{mod}_tx_gearbox")
    m_rxgb = _clean_ident(leaf_ids["gearbox_up"], f"{mod}_rx_gearbox")
    m_mdio = _clean_ident(leaf_ids["mdio_master"], f"{mod}_mdio_master")
    m_rgmii = _clean_ident(leaf_ids["rgmii_ddr_shim"], f"{mod}_rgmii_ddr_shim")

    return "\n".join([
        f"// Generated deterministically by ChipSutra datapath_graph (full 11-leaf Ethernet MAC top: {mod}).",
        f"module {mod} (",
        "  input  logic        sys_clk,",
        "  input  logic        tx_clk,",
        "  input  logic        tx_clk_90,",
        "  input  logic        rst_n,",
        "  input  logic        scan_mode,",
        "  input  logic        scan_clk,",
        "  // APB3 CSR slave interface",
        "  input  logic        psel,",
        "  input  logic        penable,",
        "  input  logic        pwrite,",
        "  input  logic [11:0] paddr,",
        "  input  logic [31:0] pwdata,",
        "  output logic [31:0] prdata,",
        "  output logic        pready,",
        "  output logic        pslverr,",
        "  output logic        irq_out,",
        "  // TX AXI4-Stream side (sys_clk domain)",
        "  input  logic        tx_valid,",
        "  input  logic [36:0] tx_data,",
        "  output logic        tx_fifo_full,",
        "  // RX AXI4-Stream side (sys_clk domain)",
        "  input  logic        rx_rd_en,",
        "  output logic [37:0] rx_data,",
        "  output logic        rx_fifo_empty,",
        "  // RGMII v2.0 PHY pins",
        "  output logic        rgmii_txc,",
        "  output logic [3:0]  rgmii_txd,",
        "  output logic        rgmii_tx_ctl,",
        "  input  logic        rgmii_rxc,",
        "  input  logic [3:0]  rgmii_rxd,",
        "  input  logic        rgmii_rx_ctl,",
        "  // MDIO management pins",
        "  output logic        mdc,",
        "  output logic        mdio_o,",
        "  output logic        mdio_oe,",
        "  input  logic        mdio_i,",
        "  output logic [15:0] mdio_rdata,",
        "  output logic        mdio_busy,",
        "  output logic        mdio_done,",
        "  // Observability / status",
        "  output logic [31:0] tx_crc_out,",
        "  output logic        tx_crc_ok,",
        "  output logic [2:0]  tx_fsm_state,",
        "  output logic [1:0]  rx_fsm_state,",
        "  output logic        link_up,",
        "  output logic [1:0]  link_speed,",
        "  output logic        link_duplex",
        ");",
        "  logic        sys_rst_n, tx_rst_n, rx_rst_n;",
        "  logic [36:0] tx_fifo_rd_data;",
        "  logic        tx_fifo_empty;",
        "  logic        tx_gb_in_ready, tx_gb_out_valid;",
        "  logic [7:0]  tx_gb_out_data;",
        "  logic [7:0]  rgmii_rx_data;",
        "  logic        rgmii_rx_dv, rgmii_rx_er;",
        "  logic        rx_gb_out_valid;",
        "  logic [31:0] rx_gb_out_data;",
        "  logic        rx_fifo_full;",
        "  logic        csr_tx_en, csr_rx_en, csr_pad_en, csr_crc_en;",
        "  logic        csr_promisc, csr_drop_err, csr_soft_rst;",
        "  logic [31:0] csr_mac_addr_lo;",
        "  logic [15:0] csr_mac_addr_hi;",
        "  logic [13:0] csr_mtu_max;",
        "  logic [3:0]  csr_irq_mask;",
        "  logic [4:0]  csr_mdio_reg_addr, csr_mdio_phy_addr;",
        "  logic        csr_mdio_rw, csr_mdio_go;",
        "  logic [15:0] csr_mdio_wdata;",
        "  logic        tx_at_init, rx_at_init;",
        "  logic [31:0] cnt_tx_ok_q, cnt_rx_ok_q;",
        "  logic        _unused_ok;",
        "",
        "  assign _unused_ok = &{1'b0, csr_pad_en, csr_promisc, csr_drop_err, csr_soft_rst,",
        "                        csr_mac_addr_lo, csr_mac_addr_hi, csr_mtu_max, csr_irq_mask,",
        "                        tx_fifo_rd_data[36:32], tx_at_init, rx_at_init};",
        "",
        "  // 1-3. Reset synchronizers for sys_clk, tx_clk, and rgmii_rxc domains.",
        f"  {m_rst} u_sys_rst_sync (.clk(sys_clk), .rst_in_n(rst_n), .scan_mode(scan_mode), .rst_out_n(sys_rst_n));",
        f"  {m_rst} u_tx_rst_sync  (.clk(tx_clk),  .rst_in_n(rst_n), .scan_mode(scan_mode), .rst_out_n(tx_rst_n));",
        f"  {m_rst} u_rx_rst_sync  (.clk(rgmii_rxc), .rst_in_n(rst_n), .scan_mode(scan_mode), .rst_out_n(rx_rst_n));",
        "",
        "  // Simple packet counters in sys_clk domain (synchronous reset matching csr_bank).",
        "  always_ff @(posedge sys_clk) begin",
        "    if (!sys_rst_n) begin",
        "      cnt_tx_ok_q <= 32'd0;",
        "      cnt_rx_ok_q <= 32'd0;",
        "    end else begin",
        "      if (tx_valid && !tx_fifo_full && csr_tx_en) cnt_tx_ok_q <= cnt_tx_ok_q + 32'd1;",
        "      if (rx_rd_en && !rx_fifo_empty && csr_rx_en) cnt_rx_ok_q <= cnt_rx_ok_q + 32'd1;",
        "    end",
        "  end",
        "",
        "  // 4. APB3 CSR Bank.",
        f"  {m_csr} u_csr_bank (",
        "    .pclk(sys_clk), .presetn(sys_rst_n),",
        "    .psel(psel), .penable(penable), .pwrite(pwrite),",
        "    .paddr(paddr), .pwdata(pwdata),",
        "    .prdata(prdata), .pready(pready), .pslverr(pslverr), .irq_out(irq_out),",
        "    .rw_mac_ctrl_tx_en(csr_tx_en), .rw_mac_ctrl_rx_en(csr_rx_en),",
        "    .rw_mac_ctrl_pad_en(csr_pad_en), .rw_mac_ctrl_crc_en(csr_crc_en),",
        "    .rw_mac_ctrl_promisc(csr_promisc), .rw_mac_ctrl_drop_err(csr_drop_err),",
        "    .rw_mac_ctrl_soft_rst(csr_soft_rst),",
        "    .hw_in_mac_status_link_up(link_up), .hw_in_mac_status_speed(link_speed),",
        "    .hw_in_mac_status_duplex(link_duplex),",
        "    .hw_in_mac_status_tx_fifo_full(tx_fifo_full),",
        "    .hw_in_mac_status_rx_fifo_empty(rx_fifo_empty),",
        "    .rw_mac_addr_lo_lower(csr_mac_addr_lo), .rw_mac_addr_hi_upper(csr_mac_addr_hi),",
        "    .rw_mtu_cfg_max_frame_len(csr_mtu_max),",
        "    .hw_set_irq_status_rx_err_irq(rgmii_rx_er),",
        "    .hw_set_irq_status_rx_ovf_irq(rx_fifo_full && rx_gb_out_valid),",
        "    .hw_set_irq_status_tx_und_irq(tx_fifo_empty && csr_tx_en),",
        "    .hw_set_irq_status_link_chg_irq(1'b0),",
        "    .rw_irq_mask_interrupt(csr_irq_mask),",
        "    .rw_mdio_ctrl_reg_addr(csr_mdio_reg_addr),",
        "    .rw_mdio_ctrl_phy_addr(csr_mdio_phy_addr),",
        "    .rw_mdio_ctrl_rw(csr_mdio_rw), .rw_mdio_ctrl_go(csr_mdio_go),",
        "    .rw_mdio_data_mdio(csr_mdio_wdata),",
        "    .hw_in_cnt_tx_ok_cnt_tx_ok(cnt_tx_ok_q),",
        "    .hw_in_cnt_rx_ok_cnt_rx_ok(cnt_rx_ok_q),",
        "    .hw_in_cnt_rx_crc_cnt_rx_crc(32'd0),",
        "    .hw_in_cnt_rx_len_cnt_rx_len(32'd0),",
        "    .hw_in_cnt_rx_drop_cnt_rx_drop(32'd0)",
        "  );",
        "",
        "  // 5. TX Async FIFO (sys_clk -> tx_clk).",
        f"  {m_txfifo} u_tx_fifo_async (",
        "    .wr_clk(sys_clk), .wr_rst_n(sys_rst_n),",
        "    .wr_en(tx_valid && csr_tx_en), .wr_data(tx_data), .full(tx_fifo_full),",
        "    .rd_clk(tx_clk), .rd_rst_n(tx_rst_n),",
        "    .rd_en(!tx_fifo_empty && tx_gb_in_ready), .rd_data(tx_fifo_rd_data), .empty(tx_fifo_empty)",
        "  );",
        "",
        "  // 6. TX Gearbox (32b -> 8b).",
        f"  {m_txgb} u_tx_gearbox (",
        "    .clk(tx_clk), .rst_n(tx_rst_n),",
        "    .in_valid(!tx_fifo_empty), .in_ready(tx_gb_in_ready), .in_data(tx_fifo_rd_data[31:0]),",
        "    .out_valid(tx_gb_out_valid), .out_ready(1'b1), .out_data(tx_gb_out_data)",
        "  );",
        "",
        "  // 7. IEEE 802.3 TX CRC-32 engine.",
        f"  {m_crc} u_crc32 (",
        "    .clk(tx_clk), .rst_n(tx_rst_n),",
        "    .init(!tx_gb_out_valid), .en(tx_gb_out_valid && csr_crc_en),",
        "    .data_in(tx_gb_out_data), .crc_out(tx_crc_out), .crc_ok(tx_crc_ok)",
        "  );",
        "",
        "  // 8. TX & RX MAC FSMs.",
        f"  {m_txf} u_tx_fsm (.clk(tx_clk), .rst_n(tx_rst_n), .step_en(tx_gb_out_valid), .alt_branch(1'b0), .state_out(tx_fsm_state), .at_init(tx_at_init));",
        f"  {m_rxf} u_rx_fsm (.clk(rgmii_rxc), .rst_n(rx_rst_n), .step_en(rgmii_rx_dv), .alt_branch(rgmii_rx_er), .state_out(rx_fsm_state), .at_init(rx_at_init));",
        "",
        "  // 9. RGMII v2.0 DDR Shim.",
        f"  {m_rgmii} u_rgmii_ddr_shim (",
        "    .tx_clk(tx_clk), .tx_clk_90(tx_clk_90),",
        "    .tx_rst_n(tx_rst_n), .rx_rst_n(rx_rst_n),",
        "    .scan_mode(scan_mode), .scan_clk(scan_clk),",
        "    .tx_data(tx_gb_out_data), .tx_en(tx_gb_out_valid), .tx_er(1'b0),",
        "    .rgmii_txc(rgmii_txc), .rgmii_txd(rgmii_txd), .rgmii_tx_ctl(rgmii_tx_ctl),",
        "    .rgmii_rxc(rgmii_rxc), .rgmii_rxd(rgmii_rxd), .rgmii_rx_ctl(rgmii_rx_ctl),",
        "    .rx_data(rgmii_rx_data), .rx_dv(rgmii_rx_dv), .rx_er(rgmii_rx_er),",
        "    .link_up(link_up), .link_speed(link_speed), .link_duplex(link_duplex)",
        "  );",
        "",
        "  // 10. RX Gearbox (8b -> 32b).",
        f"  {m_rxgb} u_rx_gearbox (",
        "    .clk(rgmii_rxc), .rst_n(rx_rst_n),",
        "    .in_valid(rgmii_rx_dv), .flush(!rgmii_rx_dv), .in_data(rgmii_rx_data),",
        "    .out_valid(rx_gb_out_valid), .out_data(rx_gb_out_data)",
        "  );",
        "",
        "  // 11. RX Async FIFO (rgmii_rxc -> sys_clk).",
        f"  {m_rxfifo} u_rx_fifo_async (",
        "    .wr_clk(rgmii_rxc), .wr_rst_n(rx_rst_n),",
        "    .wr_en(rx_gb_out_valid && !rx_fifo_full && csr_rx_en),",
        "    .wr_data({rgmii_rx_er, 5'd0, rx_gb_out_data}), .full(rx_fifo_full),",
        "    .rd_clk(sys_clk), .rd_rst_n(sys_rst_n),",
        "    .rd_en(rx_rd_en), .rd_data(rx_data), .empty(rx_fifo_empty)",
        "  );",
        "",
        "  // 12. MDIO Management Master.",
        f"  {m_mdio} u_mdio_master (",
        "    .clk(sys_clk), .rst_n(sys_rst_n),",
        "    .start(csr_mdio_go), .is_read(csr_mdio_rw),",
        "    .phy_addr(csr_mdio_phy_addr), .reg_addr(csr_mdio_reg_addr),",
        "    .wdata(csr_mdio_wdata), .rdata(mdio_rdata),",
        "    .busy(mdio_busy), .done(mdio_done),",
        "    .mdc(mdc), .mdio_o(mdio_o), .mdio_oe(mdio_oe), .mdio_i(mdio_i)",
        "  );",
        "endmodule",
        "",
    ])


def render_eth_mac_top_tb(module_name: str = "eth_mac") -> str:
    """Emit self-checking top-level smoke testbench for the 11-leaf `eth_mac` wrapper."""
    mod = _clean_ident(module_name, "eth_mac")
    return "\n".join([
        f"// Generated deterministically by ChipSutra datapath_graph ({mod} top smoke TB).",
        f"module tb_{mod};",
        "  logic        sys_clk = 0, tx_clk = 0, tx_clk_90 = 0;",
        "  logic        rst_n = 0, scan_mode = 0, scan_clk = 0;",
        "  logic        psel = 0, penable = 0, pwrite = 0;",
        "  logic [11:0] paddr = 12'd0;",
        "  logic [31:0] pwdata = 32'd0, prdata;",
        "  logic        pready, pslverr, irq_out;",
        "  logic        tx_valid = 0, tx_fifo_full;",
        "  logic [36:0] tx_data = 37'd0;",
        "  logic        rx_rd_en = 0, rx_fifo_empty;",
        "  logic [37:0] rx_data;",
        "  logic        rgmii_txc, rgmii_tx_ctl, rgmii_rxc = 0, rgmii_rx_ctl = 0;",
        "  logic [3:0]  rgmii_txd, rgmii_rxd = 4'd0;",
        "  logic        mdc, mdio_o, mdio_oe, mdio_i = 1, mdio_busy, mdio_done;",
        "  logic [15:0] mdio_rdata;",
        "  logic [31:0] tx_crc_out;",
        "  logic        tx_crc_ok, link_up, link_duplex;",
        "  logic [2:0]  tx_fsm_state;",
        "  logic [1:0]  rx_fsm_state, link_speed;",
        "",
        "  always #5 sys_clk   = ~sys_clk;",
        "  always #4 tx_clk    = ~tx_clk;",
        "  always #4 rgmii_rxc = ~rgmii_rxc;",
        "  initial begin #2 forever #4 tx_clk_90 = ~tx_clk_90; end",
        "",
        f"  {mod} dut (.*);",
        "",
        "  task automatic apb_write(input logic [11:0] addr, input logic [31:0] data);",
        "    @(posedge sys_clk);",
        "    psel <= 1'b1; pwrite <= 1'b1; paddr <= addr; pwdata <= data; penable <= 1'b0;",
        "    @(posedge sys_clk);",
        "    penable <= 1'b1;",
        "    @(posedge sys_clk);",
        "    psel <= 1'b0; penable <= 1'b0; pwrite <= 1'b0;",
        "  endtask",
        "",
        "  logic saw_tx_fsm = 0, saw_crc = 0, saw_rgmii = 0;",
        "  initial begin",
        "    repeat (5) @(posedge sys_clk);",
        "    rst_n = 1'b1;",
        "    repeat (6) @(posedge sys_clk);",
        "    // Enable tx_en (bit 0), rx_en (bit 1), crc_en (bit 3) -> 32'h0000_000B.",
        "    apb_write(12'h000, 32'h0000_000B);",
        "    repeat (4) @(posedge sys_clk);",
        "    // Push 2 TX words into TX async FIFO (sys_clk -> tx_clk).",
        "    @(posedge sys_clk); tx_valid <= 1'b1; tx_data <= {5'h01, 32'hDEAD_BEEF};",
        "    @(posedge sys_clk); tx_data  <= {5'h02, 32'hCAFE_BABE};",
        "    @(posedge sys_clk); tx_valid <= 1'b0;",
        "    repeat (40) begin",
        "      @(posedge tx_clk); #1;",
        "      if (tx_fsm_state != 3'd0) saw_tx_fsm = 1'b1;",
        "      if (tx_crc_out   != 32'hFFFF_FFFF && tx_crc_out != 32'd0) saw_crc = 1'b1;",
        "      if (rgmii_tx_ctl || rgmii_txd != 4'd0) saw_rgmii = 1'b1;",
        "    end",
        "    if (saw_tx_fsm && saw_crc && saw_rgmii) begin",
        f'      $display("PASS {mod}_top_smoke: apb_cfg=0xB tx_fsm=%0d crc=%08x rgmii_txd=%x", tx_fsm_state, tx_crc_out, rgmii_txd);',
        "    end else begin",
        f'      $display("FAIL {mod}_top_smoke: saw_tx_fsm=%0b saw_crc=%0b saw_rgmii=%0b", saw_tx_fsm, saw_crc, saw_rgmii);',
        "    end",
        "    $finish;",
        "  end",
        "endmodule",
        "",
    ])


# ---------------------------------------------------------------------------
# Built-in deterministic self-checking TB generators (Phase 4)
# ---------------------------------------------------------------------------

def render_fifo_sync_tb(module_name: str, *, width: int = 8, depth: int = 8) -> str:
    """Emit self-checking TB for `render_fifo_sync_sv`."""
    mod = _clean_ident(module_name, "fifo_sync")
    w = max(1, int(width))
    d = max(2, int(depth))
    return "\n".join([
        f"module {mod}_tb;",
        "  logic clk = 0, rst_n = 0, wr_en = 0, rd_en = 0, full, empty;",
        f"  logic {_width_decl(w)}wr_data = '0, rd_data;",
        "  always #5 clk = ~clk;",
        f"  {mod} dut(.*);",
        "  initial begin",
        "    repeat(2) @(posedge clk); @(negedge clk); rst_n = 1; #1;",
        "    if (!empty || full) $fatal(1, \"reset flags invalid\");",
        f"    for (int i = 1; i <= {d}; i++) begin",
        f"      @(negedge clk); wr_en = 1; wr_data = i[{w - 1}:0]; @(posedge clk);",
        "    end",
        "    @(negedge clk); wr_en = 0; #1;",
        "    if (!full) $fatal(1, \"expected full after depth pushes\");",
        f"    for (int i = 1; i <= {d}; i++) begin",
        f"      #1; if (rd_data !== i[{w - 1}:0]) $fatal(1, \"fifo mismatch exp=%0d got=%0d\", i, rd_data);",
        "      @(negedge clk); rd_en = 1; @(posedge clk);",
        "    end",
        "    @(negedge clk); rd_en = 0; #1;",
        "    if (!empty) $fatal(1, \"expected empty after depth pops\");",
        f"    $display(\"PASS: {mod}_tb push{d}+full+pop{d}+empty\");",
        "    $finish;",
        "  end",
        "endmodule",
        "",
    ])


def render_fifo_async_gray_tb(module_name: str, *, width: int = 8, depth: int = 4) -> str:
    """Emit dual-clock self-checking TB for `render_fifo_async_gray_sv`."""
    mod = _clean_ident(module_name, "fifo_async_gray")
    w = max(1, int(width))
    d = 4
    while d < max(4, int(depth)):
        d <<= 1
    return "\n".join([
        f"module {mod}_tb;",
        "  logic wr_clk = 0, wr_rst_n = 0, wr_en = 0, full;",
        "  logic rd_clk = 0, rd_rst_n = 0, rd_en = 0, empty;",
        f"  logic {_width_decl(w)}wr_data = '0, rd_data;",
        "  always #3 wr_clk = ~wr_clk;",
        "  always #7 rd_clk = ~rd_clk;",
        f"  {mod} dut(.*);",
        "  initial begin",
        "    repeat(3) @(posedge rd_clk);",
        "    wr_rst_n = 1; rd_rst_n = 1; #1;",
        "    if (!empty || full) $fatal(1, \"reset flags invalid\");",
        "    @(negedge wr_clk); wr_en = 1; wr_data = 1; @(posedge wr_clk);",
        "    @(negedge wr_clk); wr_en = 1; wr_data = 2; @(posedge wr_clk);",
        "    @(negedge wr_clk); wr_en = 0;",
        "    repeat(6) @(posedge rd_clk); #1;",
        "    if (empty) $fatal(1, \"expected non-empty across CDC\");",
        "    if (rd_data !== 1) $fatal(1, \"first beat exp=1 got=%0d\", rd_data);",
        "    @(negedge rd_clk); rd_en = 1; @(posedge rd_clk); @(negedge rd_clk); rd_en = 0; #1;",
        "    if (rd_data !== 2) $fatal(1, \"second beat exp=2 got=%0d\", rd_data);",
        f"    $display(\"PASS: {mod}_tb async CDC gray transfer verified (depth={d})\");",
        "    $finish;",
        "  end",
        "endmodule",
        "",
    ])


def render_skid_buf_tb(module_name: str, *, width: int = 32) -> str:
    """Emit self-checking TB for `render_skid_buf_sv`."""
    mod = _clean_ident(module_name, "skid_buf")
    w = max(1, int(width))
    return "\n".join([
        f"module {mod}_tb;",
        "  logic clk = 0, rst_n = 0, s_tvalid = 0, s_tready, m_tvalid, m_tready = 0;",
        f"  logic {_width_decl(w)}s_tdata = '0, m_tdata;",
        "  always #5 clk = ~clk;",
        f"  {mod} dut(.*);",
        "  initial begin",
        "    repeat(2) @(posedge clk); @(negedge clk); rst_n = 1; m_tready = 0;",
        f"    s_tvalid = 1; s_tdata = {w}'d11; @(posedge clk);",
        f"    @(negedge clk); s_tdata = {w}'d22; @(posedge clk); #1;",
        "    if (s_tready !== 1'b0) $fatal(1, \"expected skid backpressure stall\");",
        f"    if (m_tdata !== {w}'d11) $fatal(1, \"main beat mismatch got=%0d\", m_tdata);",
        "    @(negedge clk); s_tvalid = 0; m_tready = 1; @(posedge clk); #1;",
        f"    if (!m_tvalid || m_tdata !== {w}'d22) $fatal(1, \"skid drain mismatch got=%0d\", m_tdata);",
        f"    $display(\"PASS: {mod}_tb backpressure+skid+drain\");",
        "    $finish;",
        "  end",
        "endmodule",
        "",
    ])


def render_shift_reg_tb(module_name: str, *, width: int = 8, direction: str = "left") -> str:
    """Emit self-checking TB for `render_shift_reg_sv`."""
    mod = _clean_ident(module_name, "shift_reg")
    w = max(2, int(width))
    is_left = (direction or "left").lower() != "right"
    seed = 0xB2 & ((1 << w) - 1)
    if seed == 0:
        seed = 1
    exp_q = ((seed << 1) | 1) & ((1 << w) - 1) if is_left else ((seed >> 1) | (1 << (w - 1)))
    return "\n".join([
        f"module {mod}_tb;",
        "  logic clk = 0, rst_n = 0, load = 0, shift_en = 0, ser_in = 0, ser_out;",
        f"  logic {_width_decl(w)}par_in = {w}'d{seed}, q;",
        "  always #5 clk = ~clk;",
        f"  {mod} dut(.*);",
        "  initial begin",
        "    repeat(2) @(posedge clk); @(negedge clk); rst_n = 1; load = 1; @(posedge clk); #1;",
        f"    if (q !== {w}'d{seed}) $fatal(1, \"load fail got=%0d\", q);",
        "    @(negedge clk); load = 0; shift_en = 1; ser_in = 1'b1; @(posedge clk); #1;",
        f"    if (q !== {w}'d{exp_q}) $fatal(1, \"shift fail exp={exp_q} got=%0d\", q);",
        f"    $display(\"PASS: {mod}_tb load={seed} shift={exp_q}\");",
        "    $finish;",
        "  end",
        "endmodule",
        "",
    ])


def render_lfsr_tb(module_name: str, *, width: int = 8, seed: int = 1) -> str:
    """Emit self-checking TB for `render_lfsr_sv`."""
    mod = _clean_ident(module_name, "lfsr")
    w = max(2, int(width))
    seed_val = max(1, int(seed)) & ((1 << w) - 1)
    return "\n".join([
        f"module {mod}_tb;",
        "  logic clk = 0, rst_n = 0, en = 0;",
        f"  logic {_width_decl(w)}q;",
        "  always #5 clk = ~clk;",
        f"  {mod} dut(.*);",
        "  initial begin",
        "    repeat(2) @(posedge clk); #1;",
        f"    if (q !== {w}'d{seed_val}) $fatal(1, \"seed fail got=%0d\", q);",
        "    @(negedge clk); rst_n = 1; en = 1; repeat(5) @(posedge clk); #1;",
        f"    if (q === {w}'d0 || q === {w}'d{seed_val}) $fatal(1, \"lfsr stuck at %0d\", q);",
        f"    $display(\"PASS: {mod}_tb seed={seed_val} step5=%0d\", q);",
        "    $finish;",
        "  end",
        "endmodule",
        "",
    ])


def render_leaf_tb(node: "DataflowNode") -> Optional[str]:
    """Return a deterministic self-checking TB for any DG-2 leaf node."""
    mod = _clean_ident(node.attrs.get("module_name") or node.id, node.id)
    k = node.kind
    if k == "csr_bank":
        from rtlgen.csr_gen import render_apb_csr_tb
        return render_apb_csr_tb(mod, node.attrs.get("regs", []), addr_width=int(node.attrs.get("addr_width", 8)))
    if k == "addr_decode":
        from rtlgen.addr_decode_gen import render_apb_addr_decode_tb
        return render_apb_addr_decode_tb(mod, node.attrs.get("slots", []), addr_width=int(node.attrs.get("addr_width", 32)))
    if k == "irq_ctrl":
        from rtlgen.irq_ctrl_gen import render_irq_ctrl_tb
        return render_irq_ctrl_tb(
            mod,
            int(node.attrs.get("irq_width", node.width)),
            node.attrs.get("sources", []),
            addr_width=int(node.attrs.get("addr_width", 8)),
        )
    if k == "fsm":
        from rtlgen.fsm_gen import render_fsm_tb
        return render_fsm_tb(mod, node.attrs.get("states", []))
    if k == "fifo_sync":
        return render_fifo_sync_tb(mod, width=node.width, depth=int(node.attrs.get("depth", 8)))
    if k == "fifo_async_gray":
        return render_fifo_async_gray_tb(mod, width=node.width, depth=int(node.attrs.get("depth", 4)))
    if k == "skid_buf":
        return render_skid_buf_tb(mod, width=node.width)
    if k == "shift_reg":
        return render_shift_reg_tb(mod, width=node.width, direction=str(node.attrs.get("direction", "left")))
    if k == "lfsr":
        return render_lfsr_tb(mod, width=node.width, seed=int(node.attrs.get("seed", 1)))
    return None


@dataclass
class DataflowNode:
    id: str
    kind: str
    width: int = 1
    clock: str = ""
    reset: str = ""
    attrs: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "width": self.width,
            "clock": self.clock,
            "reset": self.reset,
            "attrs": self.attrs,
        }


@dataclass
class DataflowEdge:
    src: str
    dst: str
    port: str = "in"  # in|a|b|sel|en|clear|d|...
    width: int = 1
    label: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "src": self.src,
            "dst": self.dst,
            "port": self.port,
            "width": self.width,
            "label": self.label,
        }


@dataclass
class DataflowGraph:
    module_name: str
    nodes: List[DataflowNode] = field(default_factory=list)
    edges: List[DataflowEdge] = field(default_factory=list)

    def node_map(self) -> Dict[str, DataflowNode]:
        return {n.id: n for n in self.nodes}

    def add_node(
        self,
        node_id: str,
        kind: str,
        *,
        width: int = 1,
        clock: str = "",
        reset: str = "",
        **attrs: Any,
    ) -> DataflowNode:
        n = DataflowNode(id=node_id, kind=kind, width=width, clock=clock, reset=reset, attrs=dict(attrs))
        self.nodes.append(n)
        return n

    def add_edge(self, src: str, dst: str, *, port: str = "in", width: Optional[int] = None, label: str = "") -> DataflowEdge:
        nmap = self.node_map()
        w = width if width is not None else (nmap[src].width if src in nmap else 1)
        e = DataflowEdge(src=src, dst=dst, port=port, width=w, label=label)
        self.edges.append(e)
        return e

    def incoming(self, node_id: str) -> Dict[str, List[DataflowEdge]]:
        out: Dict[str, List[DataflowEdge]] = {}
        for e in self.edges:
            if e.dst == node_id:
                out.setdefault(e.port, []).append(e)
        return out

    def outgoing(self, node_id: str) -> List[DataflowEdge]:
        return [e for e in self.edges if e.src == node_id]

    def validate(self) -> List[Dict[str, Any]]:
        """Check structural, width, undriven, CDC, and custom_op invariants before RTL emission."""
        issues: List[Dict[str, Any]] = []
        nmap = self.node_map()
        if len(nmap) != len(self.nodes):
            issues.append({"kind": "duplicate_node_id"})

        for n in self.nodes:
            if n.kind not in _SUPPORTED_KINDS:
                issues.append({"kind": "unsupported_node_kind", "node": n.id, "node_kind": n.kind})
            if n.kind == "custom_op" and not n.attrs.get("sv"):
                issues.append({"kind": "unsynthesized_custom_op", "node": n.id})

        driven_nodes = {e.dst for e in self.edges}
        for n in self.nodes:
            if n.kind == "output" and n.id not in driven_nodes:
                issues.append({"kind": "undriven_output", "node": n.id})

        for e in self.edges:
            if e.src not in nmap or e.dst not in nmap:
                issues.append({"kind": "dangling_edge", "src": e.src, "dst": e.dst})
                continue
            sn, dn = nmap[e.src], nmap[e.dst]
            if e.port in ("d", "in") and dn.kind in ("output", "reg", "cdc_2ff", "cdc_pulse_toggle") and sn.width != dn.width:
                issues.append(
                    {
                        "kind": "width_mismatch",
                        "src": e.src,
                        "dst": e.dst,
                        "src_width": sn.width,
                        "dst_width": dn.width,
                    }
                )
            # Flag clock-domain crossing not going through a `cdc_*` or `fifo_async_gray` node.
            if sn.clock and dn.clock and sn.clock != dn.clock and not _is_cdc_safe_dst(dn.kind):
                issues.append(
                    {
                        "kind": "unsync_cdc_crossing",
                        "src": e.src,
                        "dst": e.dst,
                        "src_clock": sn.clock,
                        "dst_clock": dn.clock,
                    }
                )
        return issues

    def insert_cdc_synchronizers(self) -> List[Dict[str, Any]]:
        """DG-3: Auto-insert `cdc_2ff`, `cdc_pulse_toggle`, or `fifo_async_gray` on cross-clock edges."""
        nmap = self.node_map()
        inserted: List[Dict[str, Any]] = []
        new_edges: List[DataflowEdge] = []
        seq = 0
        for e in list(self.edges):
            sn, dn = nmap.get(e.src), nmap.get(e.dst)
            if (
                sn is not None
                and dn is not None
                and sn.clock
                and dn.clock
                and sn.clock != dn.clock
                and not _is_cdc_safe_dst(dn.kind)
            ):
                seq += 1
                is_pulse = (e.label == "pulse") or bool(sn.attrs.get("is_pulse"))
                if is_pulse and sn.width == 1:
                    sync_kind = "cdc_pulse_toggle"
                elif sn.width > 1:
                    sync_kind = "fifo_async_gray"
                else:
                    sync_kind = "cdc_2ff"

                sync_id = f"cdc_{sync_kind}_{sn.id}_to_{dn.id}_{seq}"
                sync_node = DataflowNode(
                    id=sync_id,
                    kind=sync_kind,
                    width=sn.width,
                    clock=dn.clock,
                    reset=dn.reset,
                    attrs={
                        "src_clock": sn.clock,
                        "dst_clock": dn.clock,
                        "src_reset": sn.reset,
                        "auto_inserted": True,
                        "depth": int(sn.attrs.get("cdc_depth", 4)),
                    },
                )
                self.nodes.append(sync_node)
                nmap[sync_id] = sync_node
                in_port = "wr_data" if sync_kind == "fifo_async_gray" else "in"
                new_edges.append(DataflowEdge(src=e.src, dst=sync_id, port=in_port, width=sn.width, label=e.label))
                new_edges.append(DataflowEdge(src=sync_id, dst=e.dst, port=e.port, width=sn.width, label=e.label))
                inserted.append({
                    "sync_node": sync_id,
                    "kind": sync_kind,
                    "src": e.src,
                    "dst": e.dst,
                    "src_clock": sn.clock,
                    "dst_clock": dn.clock,
                    "width": sn.width,
                })
            else:
                new_edges.append(e)
        self.edges = new_edges
        return inserted

    def build_custom_op_prompt(self, node_id: str) -> str:
        """DG-4: Build a scoped synthesis prompt using only boundary edges + linked REQ clause."""
        nmap = self.node_map()
        if node_id not in nmap:
            raise KeyError(f"Unknown node_id: {node_id}")
        n = nmap[node_id]
        mod = _clean_ident(n.attrs.get("module_name") or n.id, n.id)
        inc = [e for es in self.incoming(node_id).values() for e in es]
        out = self.outgoing(node_id)
        req_id = n.attrs.get("req_id", "")
        req_clause = n.attrs.get("req_clause", "")

        in_lines = [f"- {e.port} ({e.src}): logic {_width_decl(e.width)}[{nmap[e.src].clock or n.clock or 'clk'}]" for e in inc if e.src in nmap]
        out_port = str(n.attrs.get("out_port") or "y")
        out_lines = [f"- {out_port} (connects to {e.dst}): logic {_width_decl(e.width)}[{nmap[e.dst].clock or n.clock or 'clk'}]" for e in out if e.dst in nmap]
        return "\n".join([
            f"Synthesize ONE synthesizable IEEE 1800 SystemVerilog module named `{mod}`.",
            "Requirements:",
            f"- Clock: `{n.clock or 'clk'}`  Reset: `{n.reset or 'rst_n'}` (SYNCHRONOUS active-low ONLY: write `always_ff @(posedge {n.clock or 'clk'}) begin`, NEVER `or negedge {n.reset or 'rst_n'}`)",
            f"- Linked clause ({req_id or 'UNSPECIFIED'}): {req_clause or 'Implement node contract cleanly.'}",
            "Incoming edges:",
            *(in_lines or ["- (none)"]),
            "Outgoing edges:",
            *(out_lines or ["- (none)"]),
            "Return ONLY clean SystemVerilog inside a single ```systemverilog block (no TB, no TODO).",
        ])

    def synthesize_custom_op(
        self,
        node_id: str,
        llm_fn: Callable[[str], str],
        lint_fn: Optional[Callable[[str, str], Tuple[bool, str]]] = None,
    ) -> Dict[str, Any]:
        """DG-4: Call `llm_fn` on the scoped node prompt, verify via `lint_fn`, and store leaf SV."""
        nmap = self.node_map()
        if node_id not in nmap:
            raise KeyError(f"Unknown node_id: {node_id}")
        n = nmap[node_id]
        mod = _clean_ident(n.attrs.get("module_name") or n.id, n.id)
        prompt = self.build_custom_op_prompt(node_id)
        raw = llm_fn(prompt)
        sv = _extract_sv_block(raw)
        if n.attrs.get("sync_reset", True):
            sv = normalize_sync_reset(sv)
        ok = bool(sv and f"module {mod}" in sv)
        lint_msg = ""
        if ok and lint_fn is not None:
            ok, lint_msg = lint_fn(mod, sv)
        if ok:
            n.attrs["sv"] = sv
            n.attrs["module_name"] = mod
            n.attrs["synthesized"] = True
        return {
            "node_id": node_id,
            "module_name": mod,
            "ok": ok,
            "lint_msg": lint_msg,
            "prompt_chars": len(prompt),
            "sv": sv,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "module_name": self.module_name,
            "node_count": len(self.nodes),
            "edge_count": len(self.edges),
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
            "issues": self.validate(),
        }

    def render_hierarchy_sv(self) -> Dict[str, str]:
        """Return `{module_name: sv_text}` for all leaf nodes plus the top module."""
        out: Dict[str, str] = {}
        for n in self.nodes:
            if n.kind in _LEAF_KINDS:
                leaf_sv = _render_leaf_sv(n)
                if leaf_sv:
                    mod = _clean_ident(n.attrs.get("module_name") or n.id, n.id)
                    out[mod] = leaf_sv
        out[_clean_ident(self.module_name, "datapath_dut")] = self.render_sv(include_leaves=False)
        return out

    def lint_leaves_parallel(
        self,
        lint_fn: Callable[[str, str], Tuple[bool, str]],
        *,
        max_workers: int = 4,
    ) -> Dict[str, Dict[str, Any]]:
        """Lint all independent leaf modules concurrently via `ThreadPoolExecutor`."""
        from concurrent.futures import ThreadPoolExecutor

        leaves = self.render_hierarchy_sv()
        top_mod = _clean_ident(self.module_name, "datapath_dut")
        leaf_items = [(mod, sv) for mod, sv in leaves.items() if mod != top_mod]
        if not leaf_items:
            return {}
        workers = max(1, min(int(max_workers), len(leaf_items)))
        results: Dict[str, Dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(lint_fn, mod, sv): mod for mod, sv in leaf_items}
            for fut, mod in futs.items():
                try:
                    ok, msg = fut.result()
                except Exception as exc:
                    ok, msg = False, str(exc)
                results[mod] = {"ok": bool(ok), "message": str(msg or "")}
        return results

    def render_sv(self, *, include_leaves: bool = True) -> str:
        """Emit deterministic, Verilator `-Wall` clean IEEE 1800 SystemVerilog."""
        issues = self.validate()
        fatal = [i for i in issues if i["kind"] in ("dangling_edge", "unsupported_node_kind", "duplicate_node_id")]
        if fatal:
            raise ValueError(f"Cannot render invalid DataflowGraph: {fatal}")

        mod = _clean_ident(self.module_name, "datapath_dut")
        inputs = [n for n in self.nodes if n.kind == "input"]
        outputs = [n for n in self.nodes if n.kind == "output"]
        internals = [n for n in self.nodes if n.kind in _PRIMITIVE_KINDS and n.kind not in ("input", "output")]
        leaves = [n for n in self.nodes if n.kind in _LEAF_KINDS]

        # Full top-level wrapper for standalone SPI command slave specs.
        spi_leaves = [n for n in leaves if n.kind == "spi_slave_cmd"]
        if spi_leaves and not inputs and not outputs and len(leaves) == 1:
            spi_node = spi_leaves[0]
            top_sv = render_spi_slave_top_sv(
                mod,
                spi_node.id,
                clk_name=str(spi_node.attrs.get("sys_clk") or "clk"),
                rst_name=spi_node.reset or "rst_n",
            )
            if not include_leaves:
                return top_sv
            leaf_sv = _render_leaf_sv(spi_node) or ""
            return f"{leaf_sv}\n{top_sv}" if leaf_sv else top_sv

        # Full wired 11-leaf top-level wrapper for Ethernet MAC specs.
        if not inputs and not outputs:
            leaf_by_kind = {}
            for n in leaves:
                if n.kind == "fsm":
                    if "tx" in n.id:
                        leaf_by_kind["tx_fsm"] = n.id
                    elif "rx" in n.id:
                        leaf_by_kind["rx_fsm"] = n.id
                elif n.kind == "fifo_async_gray":
                    if "tx" in n.id:
                        leaf_by_kind["tx_fifo"] = n.id
                    elif "rx" in n.id:
                        leaf_by_kind["rx_fifo"] = n.id
                else:
                    leaf_by_kind.setdefault(n.kind, n.id)
            req_mac = {
                "rst_sync", "csr_bank", "tx_fsm", "rx_fsm", "tx_fifo", "rx_fifo",
                "crc32_eth", "gearbox_down", "gearbox_up", "mdio_master", "rgmii_ddr_shim",
            }
            if req_mac.issubset(leaf_by_kind.keys()):
                top_sv = render_eth_mac_top_sv(mod, leaf_by_kind)
                if not include_leaves:
                    return top_sv
                leaf_chunks = [_render_leaf_sv(n) or "" for n in leaves]
                return "\n".join([c for c in leaf_chunks if c] + [top_sv])

        port_lines = [f"  input  logic {_width_decl(n.width)}{n.id}" for n in inputs]
        declared_ports = {n.id for n in inputs} | {n.id for n in outputs}
        # Auto-declare implicit clock/reset ports referenced by instantiated leaves.
        implicit_ports: List[str] = []
        for n in leaves:
            if n.kind == "fifo_async_gray":
                for p in (
                    str(n.attrs.get("src_clock") or "wr_clk"),
                    str(n.attrs.get("src_reset") or n.reset or "wr_rst_n"),
                    n.clock or "rd_clk",
                    n.reset or "rd_rst_n",
                ):
                    if p not in declared_ports and p not in implicit_ports:
                        implicit_ports.append(p)
            elif n.kind in ("fifo_sync", "skid_buf", "shift_reg", "lfsr", "fsm") and (self.incoming(n.id) or self.outgoing(n.id)):
                for p in (n.clock or "clk", n.reset or "rst_n"):
                    if p not in declared_ports and p not in implicit_ports:
                        implicit_ports.append(p)
            elif n.kind == "custom_op" and n.attrs.get("sv"):
                for p in (n.clock, n.reset):
                    if p and p not in declared_ports and p not in implicit_ports:
                        implicit_ports.append(p)
        port_lines.extend(f"  input  logic {p}" for p in implicit_ports)
        port_lines.extend(f"  output logic {_width_decl(n.width)}{n.id}" for n in outputs)
        # Expose dangling instantiated leaf outputs as top-level ports (prevents UNUSEDSIGNAL).
        dangling_leaf_outs: List[DataflowNode] = []
        for n in leaves:
            if n.kind in ("fifo_async_gray", "custom_op") and not self.outgoing(n.id):
                out_nm = f"{n.id}_o"
                if out_nm not in declared_ports and out_nm not in implicit_ports:
                    dangling_leaf_outs.append(n)
                    port_lines.append(f"  output logic {_width_decl(n.width)}{out_nm}")

        lines: List[str] = [
            f"// Generated deterministically by ChipSutra datapath_graph ({len(self.nodes)} nodes, {len(self.edges)} edges).",
            f"module {mod} (",
            ",\n".join(port_lines),
            ");",
            "",
        ]
        for n in internals:
            lines.append(f"  logic {_width_decl(n.width)}{n.id};")
        for n in leaves:
            if n.kind in ("fifo_async_gray", "fifo_sync", "skid_buf", "shift_reg", "lfsr", "fsm", "custom_op"):
                if n.kind in ("fifo_async_gray", "custom_op") or self.incoming(n.id) or self.outgoing(n.id):
                    lines.append(f"  logic {_width_decl(n.width)}{n.id};")
        if internals or leaves:
            lines.append("")

        # Combinational primitive nodes
        for n in internals:
            inc = self.incoming(n.id)
            if n.kind == "const":
                val = int(n.attrs.get("value", 0))
                lines.append(f"  assign {n.id} = {n.width}'d{val};")
            elif n.kind == "op_and":
                srcs = [e.src for es in inc.values() for e in es]
                expr = " && ".join(srcs) if srcs else "1'b0"
                lines.append(f"  assign {n.id} = {expr};")
            elif n.kind == "op_or":
                srcs = [e.src for es in inc.values() for e in es]
                expr = " || ".join(srcs) if srcs else "1'b0"
                lines.append(f"  assign {n.id} = {expr};")
            elif n.kind == "op_xor":
                srcs = [e.src for es in inc.values() for e in es]
                expr = " ^ ".join(srcs) if srcs else "1'b0"
                lines.append(f"  assign {n.id} = {expr};")
            elif n.kind == "op_not":
                src = inc.get("in", [None])[0]
                src_expr = src.src if src else "1'b0"
                lines.append(f"  assign {n.id} = ~({src_expr});")
            elif n.kind == "mux2":
                sel = inc.get("sel", [None])[0]
                a = inc.get("a", [None])[0]
                b = inc.get("b", [None])[0]
                sel_expr = sel.src if sel else "1'b0"
                a_expr = a.src if a else "0"
                b_expr = b.src if b else "0"
                lines.append(f"  assign {n.id} = ({sel_expr}) ? ({b_expr}) : ({a_expr});")

        # Sequential primitive nodes (reg, counter, cdc_2ff, cdc_pulse_toggle)
        for n in internals:
            inc = self.incoming(n.id)
            clk = n.clock or "clk"
            rst = n.reset
            rst_val = int(n.attrs.get("reset_value", 0))
            if n.kind == "reg":
                d_edge = inc.get("d", inc.get("in", [None]))[0]
                en_edge = inc.get("en", [None])[0]
                en_expr = en_edge.src if en_edge else "1'b1"
                d_expr = d_edge.src if d_edge else n.id
                lines.append(f"  always_ff @(posedge {clk}) begin")
                if rst:
                    lines.append(f"    if (!{rst}) {n.id} <= {n.width}'d{rst_val};")
                    lines.append(f"    else if ({en_expr}) {n.id} <= {d_expr};")
                else:
                    lines.append(f"    if ({en_expr}) {n.id} <= {d_expr};")
                lines.append("  end")
            elif n.kind == "counter":
                en_edge = inc.get("en", [None])[0]
                clr_edge = inc.get("clear", [None])[0]
                lines.append(f"  always_ff @(posedge {clk}) begin")
                if rst and clr_edge:
                    lines.append(f"    if (!{rst} || {clr_edge.src}) {n.id} <= {n.width}'d{rst_val};")
                elif rst:
                    lines.append(f"    if (!{rst}) {n.id} <= {n.width}'d{rst_val};")
                elif clr_edge:
                    lines.append(f"    if ({clr_edge.src}) {n.id} <= {n.width}'d{rst_val};")
                if en_edge:
                    lines.append(f"    else if ({en_edge.src}) {n.id} <= {n.id} + {n.width}'d1;")
                lines.append("  end")
            elif n.kind == "cdc_2ff":
                d_edge = inc.get("in", inc.get("d", [None]))[0]
                st_name = f"{n.id}_sync_q1"
                lines.append(f"  logic {_width_decl(n.width)}{st_name};")
                lines.append(f"  always_ff @(posedge {clk}) begin")
                if rst:
                    lines.append(f"    if (!{rst}) begin {st_name} <= {n.width}'d0; {n.id} <= {n.width}'d0; end")
                    lines.append(f"    else begin {st_name} <= {d_edge.src if d_edge else '0'}; {n.id} <= {st_name}; end")
                else:
                    lines.append(f"    begin {st_name} <= {d_edge.src if d_edge else '0'}; {n.id} <= {st_name}; end")
                lines.append("  end")
            elif n.kind == "cdc_pulse_toggle":
                d_edge = inc.get("in", inc.get("d", [None]))[0]
                src_clk = str(n.attrs.get("src_clock") or "src_clk")
                src_rst = str(n.attrs.get("src_reset") or rst)
                tog = f"{n.id}_tog"
                q1, q2, q3 = f"{n.id}_q1", f"{n.id}_q2", f"{n.id}_q3"
                lines.append(f"  logic {tog}, {q1}, {q2}, {q3};")
                lines.append(f"  always_ff @(posedge {src_clk}) begin")
                d_sig = d_edge.src if d_edge else "1'b0"
                if src_rst:
                    lines.append(f"    if (!{src_rst}) {tog} <= 1'b0;")
                    lines.append(f"    else if ({d_sig}) {tog} <= ~{tog};")
                else:
                    lines.append(f"    if ({d_sig}) {tog} <= ~{tog};")
                lines.append("  end")
                lines.append(f"  always_ff @(posedge {clk}) begin")
                if rst:
                    lines.append(f"    if (!{rst}) begin {q1} <= 1'b0; {q2} <= 1'b0; {q3} <= 1'b0; end")
                    lines.append(f"    else begin {q1} <= {tog}; {q2} <= {q1}; {q3} <= {q2}; end")
                else:
                    lines.append(f"    begin {q1} <= {tog}; {q2} <= {q1}; {q3} <= {q2}; end")
                lines.append("  end")
                lines.append(f"  assign {n.id} = {q2} ^ {q3};")

        # Leaf instantiations (for fifo_async_gray & custom_op with explicit edge wiring)
        for n in leaves:
            lmod = _clean_ident(n.attrs.get("module_name") or n.id, n.id)
            inc = self.incoming(n.id)
            if n.kind == "fifo_async_gray":
                wr_clk = str(n.attrs.get("src_clock") or "wr_clk")
                wr_rst = str(n.attrs.get("src_reset") or n.reset or "wr_rst_n")
                rd_clk = n.clock or "rd_clk"
                rd_rst = n.reset or "rd_rst_n"
                d_edge = inc.get("wr_data", inc.get("in", [None]))[0]
                wr_en_e = inc.get("wr_en", [None])[0]
                rd_en_e = inc.get("rd_en", [None])[0]
                wr_en_s = wr_en_e.src if wr_en_e else "1'b1"
                rd_en_s = rd_en_e.src if rd_en_e else "1'b1"
                d_s = d_edge.src if d_edge else f"{n.width}'d0"
                lines.extend([
                    "  /* verilator lint_off PINCONNECTEMPTY */",
                    f"  {lmod} u_{n.id} (",
                    f"    .wr_clk({wr_clk}), .wr_rst_n({wr_rst}),",
                    f"    .wr_en({wr_en_s}), .wr_data({d_s}),",
                    "    .full(),",
                    f"    .rd_clk({rd_clk}), .rd_rst_n({rd_rst}),",
                    f"    .rd_en({rd_en_s}), .rd_data({n.id}),",
                    "    .empty()",
                    "  );",
                    "  /* verilator lint_on PINCONNECTEMPTY */",
                ])
            elif n.kind == "fifo_sync" and (inc or self.outgoing(n.id)):
                clk = n.clock or "clk"
                rst = n.reset or "rst_n"
                wr_en_e = inc.get("wr_en", [None])[0]
                rd_en_e = inc.get("rd_en", [None])[0]
                d_edge = inc.get("wr_data", inc.get("in", [None]))[0]
                wr_en_s = wr_en_e.src if wr_en_e else "1'b1"
                rd_en_s = rd_en_e.src if rd_en_e else "1'b1"
                d_s = d_edge.src if d_edge else f"{n.width}'d0"
                lines.extend([
                    "  /* verilator lint_off PINCONNECTEMPTY */",
                    f"  {lmod} u_{n.id} (",
                    f"    .clk({clk}), .rst_n({rst}),",
                    f"    .wr_en({wr_en_s}), .wr_data({d_s}),",
                    f"    .rd_en({rd_en_s}), .rd_data({n.id}),",
                    "    .full(), .empty()",
                    "  );",
                    "  /* verilator lint_on PINCONNECTEMPTY */",
                ])
            elif n.kind == "skid_buf" and (inc or self.outgoing(n.id)):
                clk = n.clock or "clk"
                rst = n.reset or "rst_n"
                sv_e = inc.get("s_tvalid", [None])[0]
                mr_e = inc.get("m_tready", [None])[0]
                d_edge = inc.get("s_tdata", inc.get("in", [None]))[0]
                sv_s = sv_e.src if sv_e else "1'b1"
                mr_s = mr_e.src if mr_e else "1'b1"
                d_s = d_edge.src if d_edge else f"{n.width}'d0"
                lines.extend([
                    "  /* verilator lint_off PINCONNECTEMPTY */",
                    f"  {lmod} u_{n.id} (",
                    f"    .clk({clk}), .rst_n({rst}),",
                    f"    .s_tvalid({sv_s}), .s_tready(), .s_tdata({d_s}),",
                    f"    .m_tvalid(), .m_tready({mr_s}), .m_tdata({n.id})",
                    "  );",
                    "  /* verilator lint_on PINCONNECTEMPTY */",
                ])
            elif n.kind == "shift_reg" and (inc or self.outgoing(n.id)):
                clk = n.clock or "clk"
                rst = n.reset or "rst_n"
                ld_e = inc.get("load", [None])[0]
                en_e = inc.get("shift_en", inc.get("en", [None]))[0]
                si_e = inc.get("ser_in", [None])[0]
                pi_e = inc.get("par_in", inc.get("in", [None]))[0]
                ld_s = ld_e.src if ld_e else "1'b0"
                en_s = en_e.src if en_e else "1'b1"
                si_s = si_e.src if si_e else "1'b0"
                pi_s = pi_e.src if pi_e else f"{n.width}'d0"
                lines.extend([
                    "  /* verilator lint_off PINCONNECTEMPTY */",
                    f"  {lmod} u_{n.id} (",
                    f"    .clk({clk}), .rst_n({rst}),",
                    f"    .load({ld_s}), .shift_en({en_s}),",
                    f"    .ser_in({si_s}), .par_in({pi_s}),",
                    f"    .q({n.id}), .ser_out()",
                    "  );",
                    "  /* verilator lint_on PINCONNECTEMPTY */",
                ])
            elif n.kind == "lfsr" and (inc or self.outgoing(n.id)):
                clk = n.clock or "clk"
                rst = n.reset or "rst_n"
                en_e = inc.get("en", inc.get("in", [None]))[0]
                en_s = en_e.src if en_e else "1'b1"
                lines.append(f"  {lmod} u_{n.id} (.clk({clk}), .rst_n({rst}), .en({en_s}), .q({n.id}));")
            elif n.kind == "fsm" and (inc or self.outgoing(n.id)):
                clk = n.clock or "clk"
                rst = n.reset or "rst_n"
                se_e = inc.get("step_en", inc.get("en", [None]))[0]
                ab_e = inc.get("alt_branch", [None])[0]
                se_s = se_e.src if se_e else "1'b1"
                ab_s = ab_e.src if ab_e else "1'b0"
                lines.extend([
                    "  /* verilator lint_off PINCONNECTEMPTY */",
                    f"  {lmod} u_{n.id} (",
                    f"    .clk({clk}), .rst_n({rst}),",
                    f"    .step_en({se_s}), .alt_branch({ab_s}),",
                    f"    .state_out({n.id}), .at_init()",
                    "  );",
                    "  /* verilator lint_on PINCONNECTEMPTY */",
                ])
            elif n.kind == "custom_op" and n.attrs.get("sv"):
                port_map = [f".{e.port}({e.src})" for es in inc.values() for e in es]
                if n.clock:
                    port_map.insert(0, f".{n.clock}({n.clock})")
                if n.reset:
                    port_map.insert(1 if n.clock else 0, f".{n.reset}({n.reset})")
                out_port = str(n.attrs.get("out_port") or "y")
                port_map.append(f".{out_port}({n.id})")
                lines.append(f"  {lmod} u_{n.id} ({', '.join(port_map)});")

        # Output drivers
        lines.append("")
        for n in outputs:
            inc = self.incoming(n.id)
            src_e = next((e for es in inc.values() for e in es), None)
            if src_e is not None:
                lines.append(f"  assign {n.id} = {src_e.src};")
        for n in dangling_leaf_outs:
            lines.append(f"  assign {n.id}_o = {n.id};")
        lines.append("endmodule")
        lines.append("")

        top_sv = "\n".join(lines)
        if include_leaves and leaves:
            leaf_chunks: List[str] = []
            for n in leaves:
                lsv = _render_leaf_sv(n)
                if lsv:
                    leaf_chunks.append(lsv)
            if leaf_chunks:
                return "\n".join(leaf_chunks) + "\n" + top_sv
        return top_sv


def build_counter_datapath_from_spec(
    module_name: str,
    *,
    width: int = 32,
    has_clear: bool = True,
    clock: str = "clk",
    reset: str = "rst_n",
) -> DataflowGraph:
    """Build an AXI4-Stream beat & packet counter datapath graph (0 LLM tokens)."""
    g = DataflowGraph(module_name=module_name)
    g.add_node(clock, "input", width=1, clock=clock)
    g.add_node(reset, "input", width=1, clock=clock)
    if has_clear:
        g.add_node("clear", "input", width=1, clock=clock)
    g.add_node("s_tvalid", "input", width=1, clock=clock)
    g.add_node("s_tready", "input", width=1, clock=clock)
    g.add_node("s_tlast", "input", width=1, clock=clock)

    g.add_node("beat_en", "op_and", width=1, clock=clock)
    g.add_node("pkt_en", "op_and", width=1, clock=clock)
    g.add_node("beat_cnt_r", "counter", width=width, clock=clock, reset=reset, reset_value=0)
    g.add_node("pkt_cnt_r", "counter", width=width, clock=clock, reset=reset, reset_value=0)

    g.add_node("beat_cnt", "output", width=width, clock=clock)
    g.add_node("pkt_cnt", "output", width=width, clock=clock)

    g.add_edge("s_tvalid", "beat_en", port="a")
    g.add_edge("s_tready", "beat_en", port="b")
    g.add_edge("beat_en", "pkt_en", port="a")
    g.add_edge("s_tlast", "pkt_en", port="b")

    g.add_edge("beat_en", "beat_cnt_r", port="en")
    g.add_edge("pkt_en", "pkt_cnt_r", port="en")
    if has_clear:
        g.add_edge("clear", "beat_cnt_r", port="clear")
        g.add_edge("clear", "pkt_cnt_r", port="clear")

    g.add_edge("beat_cnt_r", "beat_cnt", port="in")
    g.add_edge("pkt_cnt_r", "pkt_cnt", port="in")
    return g
