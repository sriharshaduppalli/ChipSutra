// I2C SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module i2c_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic scl_release, scl_sync, bit_advance, scl_oe, scl_out
);
  generate if (ENABLE) begin : g_assertions
    a_i2c_1: assert property (@(posedge clk) disable iff (!rst_n) (scl_release && !scl_sync |-> !bit_advance));
    a_i2c_2: assert property (@(posedge clk) disable iff (!rst_n) (scl_oe |-> !scl_out));
  end endgenerate
endmodule
