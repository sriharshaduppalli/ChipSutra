// AXIL SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module axil_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic write_commit, aw_captured, w_captured, bvalid, bready, input logic [1:0] bresp
);
  generate if (ENABLE) begin : g_assertions
    a_axil_1: assert property (@(posedge clk) disable iff (!rst_n) (write_commit |-> (aw_captured && w_captured)));
    a_axil_2: assert property (@(posedge clk) disable iff (!rst_n) (bvalid && !bready |=> bvalid && $stable(bresp)));
  end endgenerate
endmodule
