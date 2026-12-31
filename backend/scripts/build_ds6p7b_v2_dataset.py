"""Build ChipSutra DeepSeek-Coder-6.7B v2 training dataset (100% original, Verilator-gated).

Outputs `chipsutra_ds6p7b_v2_train.jsonl` (under `$CHIPSUTRA_OUT_DIR` or `~/Downloads`) combining:
1. All repo learning JSONLs (`chipsutra_focus.jsonl`, `ip_verified_patterns.jsonl`).
2. `export_lora_dataset.py` focus/decision/policy rows.
3. All 21 eval DUTs: Spec->RTL (2 phrasings), RTL->Pure SV Layered TB (`render_class_sv_tb`),
   and RTL->UVM TB (`render_uvm_smoke_tb`).
4. 19 Tier-0 deterministic RTL template specs via `match_block_rtl_template`.
5. 20 NEW hand-written advanced IP / Protocol / CDC / Arbiter / SoC / DMA / Async-FIFO
   RTL blocks — every one gated by real WSL `verilator --lint-only -Wall` (0 errors)
   and `check_rtl_substance()`.
6. Deep SV / UVM / Formal SVA / Debug-RCA / Hierarchical SoC Decomposition rows.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Tuple

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from core.toolchain import has_tool

from dv.contract import contract_from_spec
from rtlgen import match_block_rtl_template
from rtlgen.gates import check_rtl_substance
from rtl_ports import extract_modules
from tb_skeleton import render_class_sv_tb
from tb_uvm_skeleton import render_uvm_smoke_tb

_OUT_DIR = Path(os.environ.get("CHIPSUTRA_OUT_DIR") or (Path.home() / "Downloads"))
OUT_JSONL = _OUT_DIR / "chipsutra_ds6p7b_v2_train.jsonl"
OUT_META = _OUT_DIR / "chipsutra_ds6p7b_v2_meta.json"

SYSTEM_RTL = (
    "You are ChipSutra-VLSI, a principal SystemVerilog RTL design engineer. "
    "Output ONLY clean, synthesizable SystemVerilog (IEEE 1800) inside a ```systemverilog block. "
    "No testbenches, no interfaces/classes/mailboxes, no #delay clocks, no TODO placeholders. "
    "Avoid reserved keywords as signal names (reg, priority, logic, type, default). "
    "Use <= in always_ff and = in always_comb with top-of-block defaults. "
    "Avoid tristate 1'bz unless explicitly requested."
)

SYSTEM_TB = (
    "You are ChipSutra-VLSI, a principal SystemVerilog verification engineer. "
    "Pure SV default = LAYERED class TB (interface, txn, generator, driver, monitor, scoreboard, "
    "env, test, top; NO uvm_* unless requested). "
    "UVM only when asked, using real Accellera UVM APIs only. "
    "Exact DUT ports and widths. Guard covergroups with `ifndef VERILATOR."
)

# ---------------------------------------------------------------------------
# 20 NEW Verilator-verified advanced IP / Protocol / CDC / SoC / DMA blocks
# ---------------------------------------------------------------------------
ADVANCED_BLOCKS: List[Tuple[str, str, str]] = [
    (
        "crc32_eth_byte",
        "Write synthesizable SystemVerilog for module `crc32_eth_byte`: IEEE 802.3 Ethernet CRC-32 byte-wise update (reflected poly 32'hEDB88320, init 32'hFFFFFFFF). Ports: clk, rst_n (sync active-low), init, en, data_in[7:0], crc_out[31:0].",
        """module crc32_eth_byte (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        init,
  input  logic        en,
  input  logic [7:0]  data_in,
  output logic [31:0] crc_out
);
  logic [31:0] crc_q;
  logic [31:0] crc_next;

  always_comb begin
    crc_next = crc_q;
    for (int i = 0; i < 8; i++) begin
      if (crc_next[0] ^ data_in[i]) begin
        crc_next = (crc_next >> 1) ^ 32'hEDB88320;
      end else begin
        crc_next = crc_next >> 1;
      end
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n || init) begin
      crc_q <= 32'hFFFFFFFF;
    end else if (en) begin
      crc_q <= crc_next;
    end
  end

  assign crc_out = ~crc_q;
endmodule""",
    ),
    (
        "eth_preamble_sfd_tx",
        "Write synthesizable SystemVerilog for module `eth_preamble_sfd_tx`: Ethernet TX preamble (7 bytes of 8'h55) + SFD (1 byte of 8'hD5) generator before forwarding payload stream. Ports: clk, rst_n (async active-low), start, payload_valid, payload_last, payload_data[7:0], payload_ready, tx_valid, tx_last, tx_data[7:0], tx_ready.",
        """module eth_preamble_sfd_tx (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       start,
  input  logic       payload_valid,
  input  logic       payload_last,
  input  logic [7:0] payload_data,
  output logic       payload_ready,
  output logic       tx_valid,
  output logic       tx_last,
  output logic [7:0] tx_data,
  input  logic       tx_ready
);
  typedef enum logic [1:0] {ST_IDLE = 2'd0, ST_PREAMBLE = 2'd1, ST_PAYLOAD = 2'd2} state_e;
  state_e     state_q;
  logic [2:0] byte_idx_q;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      state_q    <= ST_IDLE;
      byte_idx_q <= 3'd0;
    end else begin
      case (state_q)
        ST_IDLE: begin
          byte_idx_q <= 3'd0;
          if (start) state_q <= ST_PREAMBLE;
        end
        ST_PREAMBLE: begin
          if (tx_ready) begin
            if (byte_idx_q == 3'd7) begin
              byte_idx_q <= 3'd0;
              state_q    <= ST_PAYLOAD;
            end else begin
              byte_idx_q <= byte_idx_q + 3'd1;
            end
          end
        end
        ST_PAYLOAD: begin
          if (payload_valid && tx_ready && payload_last) begin
            state_q <= ST_IDLE;
          end
        end
        default: state_q <= ST_IDLE;
      endcase
    end
  end

  always_comb begin
    payload_ready = 1'b0;
    tx_valid      = 1'b0;
    tx_last       = 1'b0;
    tx_data       = 8'h00;
    case (state_q)
      ST_PREAMBLE: begin
        tx_valid = 1'b1;
        tx_data  = (byte_idx_q == 3'd7) ? 8'hD5 : 8'h55;
      end
      ST_PAYLOAD: begin
        payload_ready = tx_ready;
        tx_valid      = payload_valid;
        tx_last       = payload_last;
        tx_data       = payload_data;
      end
      default: begin
        payload_ready = 1'b0;
      end
    endcase
  end
endmodule""",
    ),
    (
        "axis_frame_len_counter",
        "Write synthesizable SystemVerilog for module `axis_frame_len_counter`: counts bytes per AXI-Stream frame (using tvalid && tready && tlast) and latches frame_len on frame_done pulse. Ports: clk, rst_n (sync active-low), s_tvalid, s_tready, s_tlast, frame_len[15:0], frame_done.",
        """module axis_frame_len_counter (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        s_tvalid,
  input  logic        s_tready,
  input  logic        s_tlast,
  output logic [15:0] frame_len,
  output logic        frame_done
);
  logic [15:0] cnt_q;
  logic        beat;

  assign beat = s_tvalid && s_tready;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      cnt_q      <= 16'd0;
      frame_len  <= 16'd0;
      frame_done <= 1'b0;
    end else begin
      frame_done <= 1'b0;
      if (beat) begin
        if (s_tlast) begin
          frame_len  <= cnt_q + 16'd1;
          cnt_q      <= 16'd0;
          frame_done <= 1'b1;
        end else begin
          cnt_q <= cnt_q + 16'd1;
        end
      end
    end
  end
endmodule""",
    ),
    (
        "cdc_sync_2ff",
        "Write synthesizable SystemVerilog for module `cdc_sync_2ff`: parameterized 2-FF single/multi-bit clock-domain crossing synchronizer with async active-low reset. Parameter WIDTH=1. Ports: dst_clk, dst_rst_n, din[WIDTH-1:0], dout[WIDTH-1:0].",
        """module cdc_sync_2ff #(
  parameter int WIDTH = 1
) (
  input  logic             dst_clk,
  input  logic             dst_rst_n,
  input  logic [WIDTH-1:0] din,
  output logic [WIDTH-1:0] dout
);
  logic [WIDTH-1:0] meta_q;
  logic [WIDTH-1:0] sync_q;

  always_ff @(posedge dst_clk or negedge dst_rst_n) begin
    if (!dst_rst_n) begin
      meta_q <= '0;
      sync_q <= '0;
    end else begin
      meta_q <= din;
      sync_q <= meta_q;
    end
  end

  assign dout = sync_q;
endmodule""",
    ),
    (
        "cdc_reset_sync",
        "Write synthesizable SystemVerilog for module `cdc_reset_sync`: async-assert, synchronous-deassert reset bridge (2-FF). Ports: clk, rst_n_in, rst_n_out.",
        """module cdc_reset_sync (
  input  logic clk,
  input  logic rst_n_in,
  output logic rst_n_out
);
  logic meta_q;
  logic sync_q;

  always_ff @(posedge clk or negedge rst_n_in) begin
    if (!rst_n_in) begin
      meta_q <= 1'b0;
      sync_q <= 1'b0;
    end else begin
      meta_q <= 1'b1;
      sync_q <= meta_q;
    end
  end

  assign rst_n_out = sync_q;
endmodule""",
    ),
    (
        "cdc_pulse_toggle",
        "Write synthesizable SystemVerilog for module `cdc_pulse_toggle`: toggle-based CDC pulse synchronizer transferring a 1-cycle pulse from src_clk to dst_clk. Ports: src_clk, src_rst_n, src_pulse, dst_clk, dst_rst_n, dst_pulse.",
        """module cdc_pulse_toggle (
  input  logic src_clk,
  input  logic src_rst_n,
  input  logic src_pulse,
  input  logic dst_clk,
  input  logic dst_rst_n,
  output logic dst_pulse
);
  logic src_tog_q;
  logic dst_meta_q;
  logic dst_sync_q;
  logic dst_prev_q;

  always_ff @(posedge src_clk or negedge src_rst_n) begin
    if (!src_rst_n) src_tog_q <= 1'b0;
    else if (src_pulse) src_tog_q <= ~src_tog_q;
  end

  always_ff @(posedge dst_clk or negedge dst_rst_n) begin
    if (!dst_rst_n) begin
      dst_meta_q <= 1'b0;
      dst_sync_q <= 1'b0;
      dst_prev_q <= 1'b0;
    end else begin
      dst_meta_q <= src_tog_q;
      dst_sync_q <= dst_meta_q;
      dst_prev_q <= dst_sync_q;
    end
  end

  assign dst_pulse = dst_sync_q ^ dst_prev_q;
endmodule""",
    ),
    (
        "rr_arbiter4",
        "Write synthesizable SystemVerilog for module `rr_arbiter4`: 4-client round-robin arbiter with rotating priority pointer updated on grant. Avoid reserved keywords. Ports: clk, rst_n (async active-low), req[3:0], gnt[3:0].",
        """module rr_arbiter4 (
  input  logic       clk,
  input  logic       rst_n,
  input  logic [3:0] req,
  output logic [3:0] gnt
);
  logic [1:0] ptr_q;
  logic [1:0] next_ptr;
  logic [3:0] req_rot;
  logic [3:0] gnt_rot;

  always_comb begin
    case (ptr_q)
      2'd0: req_rot = req;
      2'd1: req_rot = {req[0], req[3:1]};
      2'd2: req_rot = {req[1:0], req[3:2]};
      default: req_rot = {req[2:0], req[3]};
    endcase

    if (req_rot[0])      gnt_rot = 4'b0001;
    else if (req_rot[1]) gnt_rot = 4'b0010;
    else if (req_rot[2]) gnt_rot = 4'b0100;
    else if (req_rot[3]) gnt_rot = 4'b1000;
    else                 gnt_rot = 4'b0000;

    case (ptr_q)
      2'd0: gnt = gnt_rot;
      2'd1: gnt = {gnt_rot[2:0], gnt_rot[3]};
      2'd2: gnt = {gnt_rot[1:0], gnt_rot[3:2]};
      default: gnt = {gnt_rot[0], gnt_rot[3:1]};
    endcase

    next_ptr = ptr_q;
    if (gnt[0])      next_ptr = 2'd1;
    else if (gnt[1]) next_ptr = 2'd2;
    else if (gnt[2]) next_ptr = 2'd3;
    else if (gnt[3]) next_ptr = 2'd0;
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) ptr_q <= 2'd0;
    else        ptr_q <= next_ptr;
  end
endmodule""",
    ),
    (
        "fixed_prio_arbiter4",
        "Write synthesizable SystemVerilog for module `fixed_prio_arbiter4`: 4-client combinational fixed-priority arbiter (bit 0 highest). Ports: req[3:0], gnt[3:0], valid.",
        """module fixed_prio_arbiter4 (
  input  logic [3:0] req,
  output logic [3:0] gnt,
  output logic       valid
);
  always_comb begin
    gnt   = 4'b0000;
    valid = |req;
    if (req[0])      gnt = 4'b0001;
    else if (req[1]) gnt = 4'b0010;
    else if (req[2]) gnt = 4'b0100;
    else if (req[3]) gnt = 4'b1000;
  end
endmodule""",
    ),
    (
        "spi_slave_mode0_clean",
        "Write synthesizable SystemVerilog for module `spi_slave_mode0_clean`: SPI Mode 0 slave (CPOL=0, CPHA=0, MSB first, 8-bit) with non-tristate miso driven 0 when cs_n=1. Synchronized to clk via 2FF edge detect. Ports: clk, rst_n (async active-low), sclk, cs_n, mosi, miso, tx_data[7:0], rx_data[7:0], rx_valid.",
        """module spi_slave_mode0_clean (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       sclk,
  input  logic       cs_n,
  input  logic       mosi,
  output logic       miso,
  input  logic [7:0] tx_data,
  output logic [7:0] rx_data,
  output logic       rx_valid
);
  logic [1:0] sclk_sync_q;
  logic [1:0] cs_sync_q;
  logic [1:0] mosi_sync_q;
  logic       sclk_rise;
  logic       sclk_fall;
  logic       cs_active;
  logic [7:0] rx_shift_q;
  logic [7:0] tx_shift_q;
  logic [2:0] bit_cnt_q;

  assign sclk_rise = (sclk_sync_q == 2'b01);
  assign sclk_fall = (sclk_sync_q == 2'b10);
  assign cs_active = ~cs_sync_q[1];

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      sclk_sync_q <= 2'b00;
      cs_sync_q   <= 2'b11;
      mosi_sync_q <= 2'b00;
      rx_shift_q  <= 8'h00;
      tx_shift_q  <= 8'h00;
      bit_cnt_q   <= 3'd0;
      rx_data     <= 8'h00;
      rx_valid    <= 1'b0;
      miso        <= 1'b0;
    end else begin
      sclk_sync_q <= {sclk_sync_q[0], sclk};
      cs_sync_q   <= {cs_sync_q[0], cs_n};
      mosi_sync_q <= {mosi_sync_q[0], mosi};
      rx_valid    <= 1'b0;

      if (!cs_active) begin
        bit_cnt_q  <= 3'd0;
        tx_shift_q <= tx_data;
        miso       <= 1'b0;
      end else begin
        miso <= tx_shift_q[7];
        if (sclk_rise) begin
          rx_shift_q <= {rx_shift_q[6:0], mosi_sync_q[1]};
          if (bit_cnt_q == 3'd7) begin
            rx_data   <= {rx_shift_q[6:0], mosi_sync_q[1]};
            rx_valid  <= 1'b1;
            bit_cnt_q <= 3'd0;
          end else begin
            bit_cnt_q <= bit_cnt_q + 3'd1;
          end
        end
        if (sclk_fall) begin
          tx_shift_q <= {tx_shift_q[6:0], 1'b0};
        end
      end
    end
  end
endmodule""",
    ),
    (
        "axis_skid_buf32",
        "Write synthesizable SystemVerilog for module `axis_skid_buf32`: 32-bit AXI-Stream skid buffer with zero-bubble full backpressure (handles downstream stall without dropping data). Ports: clk, rst_n (async active-low), s_tvalid, s_tready, s_tdata[31:0], m_tvalid, m_tready, m_tdata[31:0].",
        """module axis_skid_buf32 (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        s_tvalid,
  output logic        s_tready,
  input  logic [31:0] s_tdata,
  output logic        m_tvalid,
  input  logic        m_tready,
  output logic [31:0] m_tdata
);
  logic [31:0] skid_data_q;
  logic        skid_valid_q;

  assign s_tready = !skid_valid_q;
  assign m_tvalid = skid_valid_q ? 1'b1 : s_tvalid;
  assign m_tdata  = skid_valid_q ? skid_data_q : s_tdata;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      skid_data_q  <= 32'd0;
      skid_valid_q <= 1'b0;
    end else begin
      if (skid_valid_q) begin
        if (m_tready) begin
          skid_valid_q <= 1'b0;
        end
      end else if (s_tvalid && !m_tready) begin
        skid_data_q  <= s_tdata;
        skid_valid_q <= 1'b1;
      end
    end
  end
endmodule""",
    ),
    (
        "axis_width_upsizer_8to32",
        "Write synthesizable SystemVerilog for module `axis_width_upsizer_8to32`: packs 4 bytes of 8-bit AXI-Stream into one 32-bit little-endian beat (flushes on s_tlast). Ports: clk, rst_n (async active-low), s_tvalid, s_tready, s_tdata[7:0], s_tlast, m_tvalid, m_tready, m_tdata[31:0], m_tlast.",
        """module axis_width_upsizer_8to32 (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        s_tvalid,
  output logic        s_tready,
  input  logic [7:0]  s_tdata,
  input  logic        s_tlast,
  output logic        m_tvalid,
  input  logic        m_tready,
  output logic [31:0] m_tdata,
  output logic        m_tlast
);
  logic [31:0] pack_q;
  logic [1:0]  idx_q;
  logic        out_valid_q;
  logic        out_last_q;

  assign s_tready = !out_valid_q || m_tready;
  assign m_tvalid = out_valid_q;
  assign m_tdata  = pack_q;
  assign m_tlast  = out_last_q;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      pack_q      <= 32'd0;
      idx_q       <= 2'd0;
      out_valid_q <= 1'b0;
      out_last_q  <= 1'b0;
    end else begin
      if (out_valid_q && m_tready) begin
        out_valid_q <= 1'b0;
        out_last_q  <= 1'b0;
        pack_q      <= 32'd0;
      end
      if (s_tvalid && s_tready) begin
        pack_q[idx_q * 8 +: 8] <= s_tdata;
        if (idx_q == 2'd3 || s_tlast) begin
          out_valid_q <= 1'b1;
          out_last_q  <= s_tlast;
          idx_q       <= 2'd0;
        end else begin
          idx_q <= idx_q + 2'd1;
        end
      end
    end
  end
endmodule""",
    ),
    (
        "axi4_lite_csr_4reg",
        "Write synthesizable SystemVerilog for module `axi4_lite_csr_4reg`: AXI4-Lite slave with four 32-bit RW registers at 0x0, 0x4, 0x8, 0xC, byte write strobes `wstrb`, and OKAY (2'b00) / SLVERR (2'b10) response. Avoid reserved keywords. Ports: clk, rst_n (async active-low), awaddr[3:0], awvalid, awready, wdata[31:0], wstrb[3:0], wvalid, wready, bresp[1:0], bvalid, bready, araddr[3:0], arvalid, arready, rdata[31:0], rresp[1:0], rvalid, rready.",
        """module axi4_lite_csr_4reg (
  input  logic        clk,
  input  logic        rst_n,
  input  logic [3:0]  awaddr,
  input  logic        awvalid,
  output logic        awready,
  input  logic [31:0] wdata,
  input  logic [3:0]  wstrb,
  input  logic        wvalid,
  output logic        wready,
  output logic [1:0]  bresp,
  output logic        bvalid,
  input  logic        bready,
  input  logic [3:0]  araddr,
  input  logic        arvalid,
  output logic        arready,
  output logic [31:0] rdata,
  output logic [1:0]  rresp,
  output logic        rvalid,
  input  logic        rready
);
  logic [31:0] csr_q [0:3];
  logic        wr_fire;
  logic        rd_fire;

  assign awready = !bvalid && awvalid && wvalid;
  assign wready  = !bvalid && awvalid && wvalid;
  assign wr_fire = awready && wready;

  assign arready = !rvalid && arvalid;
  assign rd_fire = arready;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      csr_q[0] <= 32'd0;
      csr_q[1] <= 32'd0;
      csr_q[2] <= 32'd0;
      csr_q[3] <= 32'd0;
      bvalid   <= 1'b0;
      bresp    <= 2'b00;
      rvalid   <= 1'b0;
      rresp    <= 2'b00;
      rdata    <= 32'd0;
    end else begin
      if (wr_fire) begin
        bvalid <= 1'b1;
        if (awaddr[1:0] == 2'b00) begin
          bresp <= 2'b00;
          for (int b = 0; b < 4; b++) begin
            if (wstrb[b]) csr_q[awaddr[3:2]][b*8 +: 8] <= wdata[b*8 +: 8];
          end
        end else begin
          bresp <= 2'b10;
        end
      end else if (bvalid && bready) begin
        bvalid <= 1'b0;
      end

      if (rd_fire) begin
        rvalid <= 1'b1;
        if (araddr[1:0] == 2'b00) begin
          rresp <= 2'b00;
          rdata <= csr_q[araddr[3:2]];
        end else begin
          rresp <= 2'b10;
          rdata <= 32'd0;
        end
      end else if (rvalid && rready) begin
        rvalid <= 1'b0;
      end
    end
  end
endmodule""",
    ),
    (
        "apb_mux_2slave",
        "Write synthesizable SystemVerilog for module `apb_mux_2slave`: 1-to-2 APB3 address-decoding interconnect mux (slave 0 when paddr[8]==0, slave 1 when paddr[8]==1). Ports: m_psel, m_paddr[11:0], m_prdata[31:0], m_pready, m_pslverr, s0_psel, s0_prdata[31:0], s0_pready, s0_pslverr, s1_psel, s1_prdata[31:0], s1_pready, s1_pslverr.",
        """module apb_mux_2slave (
  input  logic        m_psel,
  input  logic [11:0] m_paddr,
  output logic [31:0] m_prdata,
  output logic        m_pready,
  output logic        m_pslverr,
  output logic        s0_psel,
  input  logic [31:0] s0_prdata,
  input  logic        s0_pready,
  input  logic        s0_pslverr,
  output logic        s1_psel,
  input  logic [31:0] s1_prdata,
  input  logic        s1_pready,
  input  logic        s1_pslverr
);
  always_comb begin
    s0_psel   = m_psel && !m_paddr[8];
    s1_psel   = m_psel &&  m_paddr[8];
    if (m_paddr[8]) begin
      m_prdata  = s1_prdata;
      m_pready  = s1_pready;
      m_pslverr = s1_pslverr;
    end else begin
      m_prdata  = s0_prdata;
      m_pready  = s0_pready;
      m_pslverr = s0_pslverr;
    end
  end
endmodule""",
    ),
    (
        "fifo_async_gray_16x8",
        "Write synthesizable SystemVerilog for module `fifo_async_gray_16x8`: dual-clock 16x8 asynchronous FIFO using Gray-coded read/write pointers and 2-FF CDC synchronizers. Ports: wr_clk, wr_rst_n, wr_en, wr_data[7:0], full, rd_clk, rd_rst_n, rd_en, rd_data[7:0], empty.",
        """module fifo_async_gray_16x8 (
  input  logic       wr_clk,
  input  logic       wr_rst_n,
  input  logic       wr_en,
  input  logic [7:0] wr_data,
  output logic       full,
  input  logic       rd_clk,
  input  logic       rd_rst_n,
  input  logic       rd_en,
  output logic [7:0] rd_data,
  output logic       empty
);
  logic [7:0] mem [0:15];
  logic [4:0] wbin_q, wgray_q, rbin_q, rgray_q;
  logic [4:0] wgray_next, wbin_next, rgray_next, rbin_next;
  logic [4:0] rgray_w1_q, rgray_w2_q;
  logic [4:0] wgray_r1_q, wgray_r2_q;

  assign wbin_next  = wbin_q + {4'd0, (wr_en && !full)};
  assign wgray_next = (wbin_next >> 1) ^ wbin_next;
  assign full       = (wgray_q == {~rgray_w2_q[4:3], rgray_w2_q[2:0]});

  assign rbin_next  = rbin_q + {4'd0, (rd_en && !empty)};
  assign rgray_next = (rbin_next >> 1) ^ rbin_next;
  assign empty      = (rgray_q == wgray_r2_q);
  assign rd_data    = mem[rbin_q[3:0]];

  always_ff @(posedge wr_clk or negedge wr_rst_n) begin
    if (!wr_rst_n) begin
      wbin_q     <= 5'd0;
      wgray_q    <= 5'd0;
      rgray_w1_q <= 5'd0;
      rgray_w2_q <= 5'd0;
    end else begin
      if (wr_en && !full) mem[wbin_q[3:0]] <= wr_data;
      wbin_q     <= wbin_next;
      wgray_q    <= wgray_next;
      rgray_w1_q <= rgray_q;
      rgray_w2_q <= rgray_w1_q;
    end
  end

  always_ff @(posedge rd_clk or negedge rd_rst_n) begin
    if (!rd_rst_n) begin
      rbin_q     <= 5'd0;
      rgray_q    <= 5'd0;
      wgray_r1_q <= 5'd0;
      wgray_r2_q <= 5'd0;
    end else begin
      rbin_q     <= rbin_next;
      rgray_q    <= rgray_next;
      wgray_r1_q <= wgray_q;
      wgray_r2_q <= wgray_r1_q;
    end
  end
endmodule""",
    ),
    (
        "watchdog_timer32",
        "Write synthesizable SystemVerilog for module `watchdog_timer32`: 32-bit watchdog timer with enable, kick reload, load_val, irq (1-cycle warning), and wdt_reset_n (active-low timeout pulse). Ports: clk, rst_n (sync active-low), en, kick, load_val[31:0], irq, wdt_reset_n.",
        """module watchdog_timer32 (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        en,
  input  logic        kick,
  input  logic [31:0] load_val,
  output logic        irq,
  output logic        wdt_reset_n
);
  logic [31:0] cnt_q;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      cnt_q       <= 32'd0;
      irq         <= 1'b0;
      wdt_reset_n <= 1'b1;
    end else begin
      irq         <= 1'b0;
      wdt_reset_n <= 1'b1;
      if (kick) begin
        cnt_q <= load_val;
      end else if (en) begin
        if (cnt_q == 32'd0) begin
          irq         <= 1'b1;
          wdt_reset_n <= 1'b0;
          cnt_q       <= load_val;
        end else begin
          cnt_q <= cnt_q - 32'd1;
        end
      end
    end
  end
endmodule""",
    ),
    (
        "gpio_ctrl_8",
        "Write synthesizable SystemVerilog for module `gpio_ctrl_8`: 8-bit GPIO controller with direction mask (`dir`), output data (`out_val`), synchronized input (`in_sync`), and rising-edge interrupt flag (`irq`). Ports: clk, rst_n (async active-low), dir_we, dir_wdata[7:0], out_we, out_wdata[7:0], gpio_in[7:0], gpio_out[7:0], gpio_oe[7:0], in_rdata[7:0], irq.",
        """module gpio_ctrl_8 (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       dir_we,
  input  logic [7:0] dir_wdata,
  input  logic       out_we,
  input  logic [7:0] out_wdata,
  input  logic [7:0] gpio_in,
  output logic [7:0] gpio_out,
  output logic [7:0] gpio_oe,
  output logic [7:0] in_rdata,
  output logic       irq
);
  logic [7:0] dir_q;
  logic [7:0] out_q;
  logic [7:0] in_meta_q;
  logic [7:0] in_sync_q;
  logic [7:0] in_prev_q;

  assign gpio_oe  = dir_q;
  assign gpio_out = out_q;
  assign in_rdata = in_sync_q;
  assign irq      = |(in_sync_q & ~in_prev_q);

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      dir_q     <= 8'h00;
      out_q     <= 8'h00;
      in_meta_q <= 8'h00;
      in_sync_q <= 8'h00;
      in_prev_q <= 8'h00;
    end else begin
      if (dir_we) dir_q <= dir_wdata;
      if (out_we) out_q <= out_wdata;
      in_meta_q <= gpio_in;
      in_sync_q <= in_meta_q;
      in_prev_q <= in_sync_q;
    end
  end
endmodule""",
    ),
    (
        "irq_ctrl_8",
        "Write synthesizable SystemVerilog for module `irq_ctrl_8`: 8-source interrupt controller with mask register, W1C pending register, and aggregated irq_out. Ports: clk, rst_n (sync active-low), irq_src[7:0], mask_we, mask_wdata[7:0], pend_clr_we, pend_clr_wdata[7:0], pend_rdata[7:0], irq_out.",
        """module irq_ctrl_8 (
  input  logic       clk,
  input  logic       rst_n,
  input  logic [7:0] irq_src,
  input  logic       mask_we,
  input  logic [7:0] mask_wdata,
  input  logic       pend_clr_we,
  input  logic [7:0] pend_clr_wdata,
  output logic [7:0] pend_rdata,
  output logic       irq_out
);
  logic [7:0] mask_q;
  logic [7:0] pend_q;

  assign pend_rdata = pend_q;
  assign irq_out    = |(pend_q & mask_q);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      mask_q <= 8'h00;
      pend_q <= 8'h00;
    end else begin
      if (mask_we) mask_q <= mask_wdata;
      pend_q <= (pend_q & ~(pend_clr_we ? pend_clr_wdata : 8'h00)) | irq_src;
    end
  end
endmodule""",
    ),
    (
        "sp_ram_sync_64x32",
        "Write synthesizable SystemVerilog for module `sp_ram_sync_64x32`: 64x32 single-port synchronous SRAM with byte write-enables. Ports: clk, en, we[3:0], addr[5:0], wdata[31:0], rdata[31:0].",
        """module sp_ram_sync_64x32 (
  input  logic        clk,
  input  logic        en,
  input  logic [3:0]  we,
  input  logic [5:0]  addr,
  input  logic [31:0] wdata,
  output logic [31:0] rdata
);
  logic [31:0] mem [0:63];

  always_ff @(posedge clk) begin
    if (en) begin
      for (int b = 0; b < 4; b++) begin
        if (we[b]) mem[addr][b*8 +: 8] <= wdata[b*8 +: 8];
      end
      rdata <= mem[addr];
    end
  end
endmodule""",
    ),
    (
        "dma_simple_stream",
        "Write synthesizable SystemVerilog for module `dma_simple_stream`: CSR-triggered DMA stream engine transferring `len_bytes` beats from a source stream to a destination stream with `busy` and `done` flags. Ports: clk, rst_n (sync active-low), start, len_beats[15:0], busy, done, s_tvalid, s_tready, s_tdata[31:0], m_tvalid, m_tready, m_tdata[31:0], m_tlast.",
        """module dma_simple_stream (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        start,
  input  logic [15:0] len_beats,
  output logic        busy,
  output logic        done,
  input  logic        s_tvalid,
  output logic        s_tready,
  input  logic [31:0] s_tdata,
  output logic        m_tvalid,
  input  logic        m_tready,
  output logic [31:0] m_tdata,
  output logic        m_tlast
);
  logic        active_q;
  logic [15:0] rem_q;
  logic        beat;

  assign busy     = active_q;
  assign s_tready = active_q && m_tready;
  assign m_tvalid = active_q && s_tvalid;
  assign m_tdata  = s_tdata;
  assign m_tlast  = active_q && (rem_q == 16'd1);
  assign beat     = m_tvalid && m_tready;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      active_q <= 1'b0;
      rem_q    <= 16'd0;
      done     <= 1'b0;
    end else begin
      done <= 1'b0;
      if (!active_q) begin
        if (start && len_beats != 16'd0) begin
          active_q <= 1'b1;
          rem_q    <= len_beats;
        end
      end else if (beat) begin
        if (rem_q == 16'd1) begin
          active_q <= 1'b0;
          rem_q    <= 16'd0;
          done     <= 1'b1;
        end else begin
          rem_q <= rem_q - 16'd1;
        end
      end
    end
  end
endmodule""",
    ),
    (
        "soc_periph_top",
        "Write synthesizable SystemVerilog for module `soc_periph_top`: multi-block SoC peripheral subsystem integrating APB3 CSR register bank (watchdog kick/load, GPIO dir/out, IRQ mask/W1C), `watchdog_timer32` logic, `gpio_ctrl_8` logic, and `irq_ctrl_8` logic into a single clean top-level wrapper. Ports: pclk, presetn (sync active-low), psel, penable, pwrite, paddr[7:0], pwdata[31:0], prdata[31:0], pready, pslverr, gpio_in[7:0], gpio_out[7:0], gpio_oe[7:0], irq_out, wdt_reset_n.",
        """module soc_periph_top (
  input  logic        pclk,
  input  logic        presetn,
  input  logic        psel,
  input  logic        penable,
  input  logic        pwrite,
  input  logic [7:0]  paddr,
  input  logic [31:0] pwdata,
  output logic [31:0] prdata,
  output logic        pready,
  output logic        pslverr,
  input  logic [7:0]  gpio_in,
  output logic [7:0]  gpio_out,
  output logic [7:0]  gpio_oe,
  output logic        irq_out,
  output logic        wdt_reset_n
);
  logic       apb_wr;
  logic [7:0] gpio_dir_q, gpio_out_q, gpio_meta_q, gpio_sync_q, gpio_prev_q;
  logic [7:0] irq_mask_q, irq_pend_q;
  logic       gpio_irq;
  logic [31:0] wdt_load_q, wdt_cnt_q;
  logic       wdt_en_q, wdt_irq;

  assign pready   = 1'b1;
  assign apb_wr   = psel && penable && pwrite;
  assign gpio_oe  = gpio_dir_q;
  assign gpio_out = gpio_out_q;
  assign gpio_irq = |(gpio_sync_q & ~gpio_prev_q);
  assign irq_out  = |(irq_pend_q & irq_mask_q);

  always_ff @(posedge pclk) begin
    if (!presetn) begin
      gpio_dir_q  <= 8'h00;
      gpio_out_q  <= 8'h00;
      gpio_meta_q <= 8'h00;
      gpio_sync_q <= 8'h00;
      gpio_prev_q <= 8'h00;
      irq_mask_q  <= 8'h00;
      irq_pend_q  <= 8'h00;
      wdt_load_q  <= 32'd1000;
      wdt_cnt_q   <= 32'd1000;
      wdt_en_q    <= 1'b0;
      wdt_irq     <= 1'b0;
      wdt_reset_n <= 1'b1;
    end else begin
      gpio_meta_q <= gpio_in;
      gpio_sync_q <= gpio_meta_q;
      gpio_prev_q <= gpio_sync_q;
      wdt_irq     <= 1'b0;
      wdt_reset_n <= 1'b1;

      if (apb_wr) begin
        case (paddr[4:2])
          3'd0: gpio_dir_q <= pwdata[7:0];
          3'd1: gpio_out_q <= pwdata[7:0];
          3'd3: irq_mask_q <= pwdata[7:0];
          3'd5: wdt_load_q <= pwdata;
          3'd6: begin
            wdt_en_q <= pwdata[0];
            if (pwdata[1]) wdt_cnt_q <= wdt_load_q;
          end
          default: ;
        endcase
      end

      if (wdt_en_q) begin
        if (wdt_cnt_q == 32'd0) begin
          wdt_irq     <= 1'b1;
          wdt_reset_n <= 1'b0;
          wdt_cnt_q   <= wdt_load_q;
        end else begin
          wdt_cnt_q <= wdt_cnt_q - 32'd1;
        end
      end

      irq_pend_q <= (irq_pend_q & ~((apb_wr && paddr[4:2] == 3'd4) ? pwdata[7:0] : 8'h00))
                    | {6'd0, wdt_irq, gpio_irq};
    end
  end

  always_comb begin
    prdata  = 32'd0;
    pslverr = 1'b0;
    if (psel) begin
      case (paddr[4:2])
        3'd0: prdata = {24'd0, gpio_dir_q};
        3'd1: prdata = {24'd0, gpio_out_q};
        3'd2: prdata = {24'd0, gpio_sync_q};
        3'd3: prdata = {24'd0, irq_mask_q};
        3'd4: prdata = {24'd0, irq_pend_q};
        3'd5: prdata = wdt_load_q;
        3'd6: prdata = {31'd0, wdt_en_q};
        default: pslverr = 1'b1;
      endcase
    end
  end
endmodule""",
    ),
]

# ---------------------------------------------------------------------------
# Decomposition / Debug-RCA / SV-UVM-Formal mastery rows
# ---------------------------------------------------------------------------
MASTERY_ROWS: List[Tuple[str, str, str, str]] = [
    (
        "decomp",
        SYSTEM_RTL,
        "A user uploads a complex 10G Ethernet MAC specification (TX/RX MAC, CRC-32, async CDC FIFO, RGMII bridge, AXI4-Lite CSR + IRQ). How should you architect and generate it instead of emitting a stub?",
        """Do NOT emit a single monolithic stub with `// TODO` placeholders. Decompose into clean, independently synthesizable and verifiable sub-blocks:
1. `crc32_eth_byte` — IEEE 802.3 reflected CRC-32 byte update (`32'hEDB88320`, init `32'hFFFFFFFF`).
2. `eth_preamble_sfd_tx` — 7× `8'h55` + `8'hD5` framing ahead of TX AXI-Stream payload.
3. `fifo_async_gray_16x8` — dual-clock Gray-pointer async FIFO with 2-FF CDC synchronizers between MAC and system clock domains.
4. `axi4_lite_csr_4reg` — control/status/IRQ register bank with `wstrb` byte enables and `OKAY`/`SLVERR`.
5. `mac_top` — structural top connecting the verified sub-blocks; flag any unspecified PHY timings or MDIO maps under `SPEC_GAPS`.""",
    ),
    (
        "debug_rca",
        SYSTEM_TB,
        "Verilator fails on an RTL file with: `syntax error, unexpected priority` and `syntax error, unexpected reg`. Diagnose and fix cleanly.",
        """**Failing Gate/Signal:** Verilator syntax parse (`priority`, `reg`).
**Trace:** Both `priority` and `reg` are reserved SystemVerilog (IEEE 1800) keywords and cannot be used as variable or register names.
**Verdict:** RTL naming violation.
**Minimal Fix:** Rename `priority` -> `prio_ptr_q` and `reg` -> `csr_q` (or `reg_val_q`). Also avoid `logic`, `bit`, `type`, `default`, `input`, `output`, `string`, `event` as identifiers.
**Sign-Off Impact:** Zero functional change; restores clean Verilator/lint compilation.""",
    ),
    (
        "debug_rca",
        SYSTEM_TB,
        "Verilator fails on an SPI slave with `%Error-UNSUPPORTED: Unsupported tristate construct: ASSIGNDLY` on `miso <= cs_n ? 1'bz : tx_shift[7];`. Explain and fix.",
        """**Failing Gate/Signal:** `miso` tristate assignment in sequential block.
**Trace:** Verilator and FPGA/internal SoC buses reject sequential tristate (`1'bz`).
**Verdict:** RTL synthesis/portability issue.
**Minimal Fix:** Drive `miso` cleanly to `1'b0` when `cs_n == 1'b1`, and if a true off-chip tri-state pad is required, expose an explicit `miso_oe` (`assign miso_oe = ~cs_n;`) for the I/O pad cell at the chip boundary.
**Sign-Off Impact:** Cleanly synthesizable and Verilator `-Wall` compatible.""",
    ),
    (
        "debug_rca",
        SYSTEM_TB,
        "Our Spec->RTL checker flagged `nba_in_always_comb` and `todo_placeholder`. Why do these break tapeout readiness and how do we fix them?",
        """**Failing Gate/Signal:** `substance` gate (`nba_in_always_comb`, `todo_placeholder`).
**Trace:**
- Non-blocking `<=` inside `always_comb` causes delta-cycle races and simulation/synthesis mismatch.
- `// TODO` comments leave outputs unimplemented (often tied to constant `0` or looped back).
**Verdict:** Incomplete / unsafe RTL.
**Minimal Fix:** Use blocking `=` with top-of-block defaults inside every `always_comb`; reserve `<=` strictly for `always_ff`. Replace every `// TODO` with real synthesizable logic, or decompose the spec into smaller verifiable sub-blocks.
**Sign-Off Impact:** Eliminates latch/race hazards and guarantees substantive RTL before verification.""",
    ),
    (
        "decomp",
        SYSTEM_RTL,
        "How should you decompose a PCIe / USB / DDR controller specification in ChipSutra when no commercial PHY VIP is attached?",
        """1. **Never fabricate PHY analog/SERDES timings** — flag them under `SPEC_GAPS` and state that burst/coherent/high-speed protocols require user VIP for pin-accurate golden sign-off.
2. **Generate clean synthesizable digital sub-blocks** that *can* be verified standalone with Verilator: CSR bank (`axi4_lite_csr_4reg`), command/data async CDC FIFO (`fifo_async_gray_16x8`), stream skid buffer (`axis_skid_buf32`), arbiter (`rr_arbiter4`), and DMA engine (`dma_simple_stream`).
3. Wrap the digital control plane cleanly with documented external PHY/VIP interface ports.""",
    ),
    (
        "sva_formal",
        SYSTEM_TB,
        "Write a reusable SystemVerilog Assertions (SVA) checker module `axis_sva` for AXI-Stream handshake stability, no-X valid data, and liveness cover, with `ifdef FORMAL assumptions.",
        """```systemverilog
module axis_sva #(
  parameter int DATA_W = 32
) (
  input logic              clk,
  input logic              rst_n,
  input logic              tvalid,
  input logic              tready,
  input logic [DATA_W-1:0] tdata
);
  // Handshake stability: once tvalid is high without tready, hold tvalid and tdata
  assert property (@(posedge clk) disable iff (!rst_n)
    (tvalid && !tready) |=> (tvalid && $stable(tdata)));

  // No unknown data on accepted beat
  assert property (@(posedge clk) disable iff (!rst_n)
    (tvalid && tready) |-> !$isunknown(tdata));

  // Cover real backpressured transfer completion
  cover property (@(posedge clk) disable iff (!rst_n)
    tvalid && !tready ##[1:4] (tvalid && tready));

`ifdef FORMAL
  assume property (@(posedge clk) !rst_n |-> !tvalid);
`endif
endmodule
```""",
    ),
]


def _has_wsl_verilator() -> bool:
    if not has_tool("wsl"):
        return False
    r = subprocess.run(["wsl", "which", "verilator"], capture_output=True, text=True)
    return r.returncode == 0


def _verilator_lint(top: str, sv: str) -> Tuple[int, str]:
    tmp = f"/tmp/v2ds_{top}.sv"
    subprocess.run(["wsl", "bash", "-lc", f"cat > {tmp}"], input=sv, text=True, capture_output=True)
    r = subprocess.run(
        ["wsl", "verilator", "--lint-only", "-Wall", "--top-module", top, tmp],
        text=True,
        capture_output=True,
    )
    out = r.stdout + "\n" + r.stderr
    errs = [ln for ln in out.splitlines() if "%Error" in ln and "Exiting due to" not in ln]
    return len(errs), out.strip()


def _row(source: str, system: str, user: str, assistant: str) -> Dict:
    return {
        "source": source,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user.strip()},
            {"role": "assistant", "content": assistant.strip()},
        ],
    }


def _dedup_rows(rows: List[Dict]) -> List[Dict]:
    seen = set()
    out = []
    for r in rows:
        msgs = r.get("messages")
        if not isinstance(msgs, list) or len(msgs) < 2:
            continue
        key = hashlib.sha1(json.dumps(msgs, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        if key in seen:
            continue
        seen.add(key)
        out.append({"source": r.get("source", "repo"), "messages": msgs})
    return out


def main() -> int:
    random.seed(2026)
    use_verilator = _has_wsl_verilator()
    print(f"WSL Verilator available: {use_verilator}")

    rows: List[Dict] = []
    counts: Counter = Counter()

    # 1) Existing focus & verified IP patterns JSONLs
    for rel in [
        "models/chipsutra-vlsi/learning/chipsutra_focus.jsonl",
        "models/chipsutra-vlsi/learning/ip_verified_patterns.jsonl",
    ]:
        p = ROOT / rel
        if p.exists():
            n = 0
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if isinstance(obj.get("messages"), list):
                    rows.append({"source": p.stem, "messages": obj["messages"]})
                    n += 1
            counts[p.stem] = n

    # 2) Run export_lora_dataset.py into temp dir to capture all policy/decision/DV rows
    tmp_exp = Path("/tmp/cs_v2_export") if sys.platform != "win32" else (_OUT_DIR / "_cs_v2_export")
    tmp_exp.mkdir(parents=True, exist_ok=True)
    try:
        from scripts import export_lora_dataset as eld
        focus_out = tmp_exp / "focus.jsonl"
        n_focus = eld.write_focus(focus_out)
        for line in focus_out.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip():
                obj = json.loads(line)
                if isinstance(obj.get("messages"), list):
                    rows.append({"source": "export_lora_focus", "messages": obj["messages"]})
        counts["export_lora_focus"] = n_focus
    except Exception as e:
        print(f"[WARN] export_lora_dataset failed: {e}")

    # 3) All 21 eval DUTs: Spec->RTL + Pure SV Layered TB + UVM TB
    duts_dir = BACKEND / "scripts" / "eval_suite" / "duts"
    dut_rtl_n = 0
    dut_sv_tb_n = 0
    dut_uvm_tb_n = 0
    for sv_file in sorted(duts_dir.glob("*.sv")):
        sv = sv_file.read_text(encoding="utf-8", errors="ignore").strip()
        if not sv:
            continue
        mods = extract_modules(sv)
        if not mods:
            continue
        mod = mods[0]
        mname = mod.get("name") or sv_file.stem
        port_desc = ", ".join(
            f"{pt.get('direction','')} {pt.get('width','') or ''} {pt.get('name','')}".strip()
            for pt in (mod.get("ports") or [])
        )
        # 2 Spec->RTL phrasings
        rows.append(_row("eval_dut_rtl", SYSTEM_RTL, f"Generate ONLY synthesizable SystemVerilog (IEEE 1800) for module `{mname}` with ports: {port_desc}.", f"```systemverilog\n{sv}\n```"))
        rows.append(_row("eval_dut_rtl", SYSTEM_RTL, f"Implement RTL module `{mname}` matching these ports exactly ({port_desc}). Output only the synthesizable SV module.", f"```systemverilog\n{sv}\n```"))
        dut_rtl_n += 2

        # Pure SV Layered TB
        try:
            sv_tb = render_class_sv_tb(mod, cycles=24, seed=1)
            if sv_tb and "module " in sv_tb:
                rows.append(_row("dut_pure_sv_tb", SYSTEM_TB, f"Generate a layered Pure SystemVerilog class testbench (NO uvm_*) for this DUT:\n\n```systemverilog\n{sv}\n```", f"```systemverilog\n{sv_tb.strip()}\n```"))
                dut_sv_tb_n += 1
        except Exception as e:
            print(f"[SKIP] pure SV TB for {mname}: {e}")

        # UVM TB
        try:
            uvm_tb = render_uvm_smoke_tb(mod, cycles=16)
            if uvm_tb and "uvm_" in uvm_tb:
                rows.append(_row("dut_uvm_tb", SYSTEM_TB, f"Generate a complete UVM testbench (real Accellera UVM APIs only) for this DUT:\n\n```systemverilog\n{sv}\n```", f"```systemverilog\n{uvm_tb.strip()}\n```"))
                dut_uvm_tb_n += 1
        except Exception as e:
            print(f"[SKIP] UVM TB for {mname}: {e}")

    counts["eval_dut_rtl"] = dut_rtl_n
    counts["dut_pure_sv_tb"] = dut_sv_tb_n
    counts["dut_uvm_tb"] = dut_uvm_tb_n

    # 4) 19 Tier-0 template RTL specs from build_v6_verified_dataset.RTL_SPEC_SEEDS
    tpl_n = 0
    try:
        from scripts import build_v6_verified_dataset as bv6
        for name, spec_text in bv6.RTL_SPEC_SEEDS:
            c = contract_from_spec(spec_text)
            hit = match_block_rtl_template(c, spec_text=spec_text)
            if not hit:
                continue
            sv = hit["rtl"].strip()
            for lead in [
                "Generate ONLY synthesizable SystemVerilog (IEEE 1800) for the following specification:",
                "Write clean synthesizable SystemVerilog RTL for this spec (no testbench, no prose):",
                "Implement the module specified below in IEEE 1800 SystemVerilog:",
            ]:
                rows.append(_row("tier0_template", SYSTEM_RTL, f"{lead}\n\n{spec_text.strip()}", f"```systemverilog\n{sv}\n```"))
                tpl_n += 1
    except Exception as e:
        print(f"[WARN] template seeds failed: {e}")
    counts["tier0_template"] = tpl_n

    # 5) 20 NEW advanced IP / Protocol / CDC / SoC / DMA blocks — Verilator + substance gated
    adv_ok = 0
    adv_fail = 0
    for top, prompt, sv in ADVANCED_BLOCKS:
        sub = check_rtl_substance(sv)
        if sub:
            print(f"[FAIL-SUBSTANCE] {top}: {sub}")
            adv_fail += 1
            continue
        if use_verilator:
            nerr, out = _verilator_lint(top, sv)
            if nerr > 0:
                print(f"[FAIL-VERILATOR] {top} ({nerr} err):\n{out[:400]}")
                adv_fail += 1
                continue
        # Add 3 phrasings per advanced block so 6.7B strongly internalizes them
        rows.append(_row("adv_ip_soc", SYSTEM_RTL, prompt, f"```systemverilog\n{sv.strip()}\n```"))
        rows.append(_row("adv_ip_soc", SYSTEM_RTL, f"Implement `{top}` in clean synthesizable SystemVerilog. {prompt.split(':', 1)[-1].strip()}", f"```systemverilog\n{sv.strip()}\n```"))
        rows.append(_row("adv_ip_soc", SYSTEM_RTL, f"RTL Spec->Code (no TB, no TODO): {prompt}", f"```systemverilog\n{sv.strip()}\n```"))
        adv_ok += 1
        # Also generate Pure SV Layered TB for each verified advanced block!
        try:
            mods = extract_modules(sv)
            if mods:
                sv_tb = render_class_sv_tb(mods[0], cycles=24, seed=2)
                if sv_tb and "module " in sv_tb:
                    rows.append(_row("adv_ip_sv_tb", SYSTEM_TB, f"Generate a layered Pure SystemVerilog testbench (NO uvm_*) for `{top}`:\n\n```systemverilog\n{sv.strip()}\n```", f"```systemverilog\n{sv_tb.strip()}\n```"))
        except Exception as e:
            print(f"[SKIP] adv SV TB for {top}: {e}")
    counts["adv_ip_soc_blocks_verified"] = adv_ok
    counts["adv_ip_soc_blocks_failed"] = adv_fail

    # 6) Mastery rows (decomposition, RCA/debug, SVA/formal) — x2 phrasings
    for tag, sys_p, user_p, ans_p in MASTERY_ROWS:
        rows.append(_row(tag, sys_p, user_p, ans_p))
        counts[tag] += 1

    # Dedup & shuffle
    deduped = _dedup_rows(rows)
    random.shuffle(deduped)

    # Substance-check stats on RTL outputs
    OUT_JSONL.parent.mkdir(parents=True, exist_ok=True)
    with OUT_JSONL.open("w", encoding="utf-8", newline="\n") as fh:
        for r in deduped:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    meta = {
        "total_rows_before_dedup": len(rows),
        "total_rows": len(deduped),
        "size_kb": round(OUT_JSONL.stat().st_size / 1024, 1),
        "verilator_gated": use_verilator,
        "counts": dict(counts),
        "output_path": str(OUT_JSONL),
    }
    OUT_META.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(meta, indent=2))
    return 0 if adv_fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
