// RESET SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module reset_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic domain_rst_n, power_good, clock_ready, release_allowed, reset_request, reset_cause_valid
);
  generate if (ENABLE) begin : g_assertions
    a_reset_1: assert property (@(posedge clk) disable iff (!rst_n) ($rose(domain_rst_n) |-> (power_good && clock_ready && release_allowed)));
    a_reset_2: assert property (@(posedge clk) disable iff (!rst_n) (!release_allowed && !domain_rst_n |=> !domain_rst_n));
    a_reset_3: assert property (@(posedge clk) disable iff (!rst_n) (reset_request |=> reset_cause_valid));
  end endgenerate
endmodule
