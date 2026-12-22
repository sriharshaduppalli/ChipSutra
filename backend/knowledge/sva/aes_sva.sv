// AES SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module aes_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic start_accept, busy, key_update_allowed, done, result_valid, zeroize_complete, input logic [127:0] active_key, sensitive_state
);
  generate if (ENABLE) begin : g_assertions
    a_aes_1: assert property (@(posedge clk) disable iff (!rst_n) (start_accept |-> !busy));
    a_aes_2: assert property (@(posedge clk) disable iff (!rst_n) (busy && !key_update_allowed |=> $stable(active_key)));
    a_aes_3: assert property (@(posedge clk) disable iff (!rst_n) (done |-> result_valid));
    a_aes_4: assert property (@(posedge clk) disable iff (!rst_n) (zeroize_complete |-> (sensitive_state == '0)));
  end endgenerate
endmodule
