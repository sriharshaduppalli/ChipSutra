// DDR SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module ddr_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic normal_cmd_issue, init_done, phy_ready, cmd_issue, cmd_timing_eligible, refresh_issue, refresh_legal
);
  generate if (ENABLE) begin : g_assertions
    a_ddr_1: assert property (@(posedge clk) disable iff (!rst_n) (normal_cmd_issue |-> (init_done && phy_ready)));
    a_ddr_2: assert property (@(posedge clk) disable iff (!rst_n) (cmd_issue |-> cmd_timing_eligible));
    a_ddr_3: assert property (@(posedge clk) disable iff (!rst_n) (refresh_issue |-> refresh_legal));
  end endgenerate
endmodule
