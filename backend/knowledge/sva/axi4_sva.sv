// AXI4 SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module axi4_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic awvalid, awready, wvalid, wready, wlast, input logic [31:0] awaddr, wdata, input logic [7:0] awlen, input logic [2:0] awsize, input logic [1:0] awburst, input logic [3:0] awid, wstrb, input logic [8:0] beat_index, burst_len_q
);
  generate if (ENABLE) begin : g_assertions
    a_axi4_1: assert property (@(posedge clk) disable iff (!rst_n) (awvalid && !awready |=> awvalid && $stable({awaddr,awlen,awsize,awburst,awid})));
    a_axi4_2: assert property (@(posedge clk) disable iff (!rst_n) (wvalid && !wready |=> wvalid && $stable({wdata,wstrb,wlast})));
    a_axi4_3: assert property (@(posedge clk) disable iff (!rst_n) (wvalid && wready |-> (wlast == (beat_index == burst_len_q))));
  end endgenerate
endmodule
