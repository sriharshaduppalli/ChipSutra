// SPI SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module spi_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic busy, sclk, cpol, shift_event, cs_n, done, input logic [15:0] bit_count, frame_bits
);
  generate if (ENABLE) begin : g_assertions
    a_spi_1: assert property (@(posedge clk) disable iff (!rst_n) (!busy |-> (sclk == cpol)));
    a_spi_2: assert property (@(posedge clk) disable iff (!rst_n) (shift_event |-> !cs_n));
    a_spi_3: assert property (@(posedge clk) disable iff (!rst_n) (done |-> (bit_count == frame_bits)));
  end endgenerate
endmodule
