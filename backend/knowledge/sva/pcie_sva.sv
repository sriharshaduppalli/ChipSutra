// PCIE SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module pcie_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic tlp_tx_valid, link_tx_allowed, np_req_issue, cpl_accept, completion_matches_request, input logic [7:0] req_tag, input logic [255:0] tag_busy, input logic [15:0] tx_credit_used, tx_credit_limit
);
  generate if (ENABLE) begin : g_assertions
    a_pcie_1: assert property (@(posedge clk) disable iff (!rst_n) (tlp_tx_valid |-> link_tx_allowed));
    a_pcie_2: assert property (@(posedge clk) disable iff (!rst_n) (np_req_issue |-> !tag_busy[req_tag]));
    a_pcie_3: assert property (@(posedge clk) disable iff (!rst_n) (cpl_accept |-> completion_matches_request));
    a_pcie_4: assert property (@(posedge clk) disable iff (!rst_n) (tx_credit_used <= tx_credit_limit));
  end endgenerate
endmodule
