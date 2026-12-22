// FIFO SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module fifo_sva #(parameter int unsigned DEPTH = 16, parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic read_accept, write_accept, empty, full, flush, input logic [31:0] occupancy, wr_ptr
);
  generate if (ENABLE) begin : g_assertions
    a_fifo_1: assert property (@(posedge clk) disable iff (!rst_n) (occupancy <= DEPTH));
    a_fifo_2: assert property (@(posedge clk) disable iff (!rst_n) (read_accept |-> !empty));
    a_fifo_3: assert property (@(posedge clk) disable iff (!rst_n) (write_accept |-> !full));
    a_fifo_4: assert property (@(posedge clk) disable iff (!rst_n) (!write_accept && !flush |=> $stable(wr_ptr)));
  end endgenerate
endmodule
