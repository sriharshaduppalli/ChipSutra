// UART SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module uart_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic rx_commit, frame_valid, framing_error, fifo_write, fifo_full, fifo_read
);
  generate if (ENABLE) begin : g_assertions
    a_uart_1: assert property (@(posedge clk) disable iff (!rst_n) (rx_commit |-> frame_valid));
    a_uart_2: assert property (@(posedge clk) disable iff (!rst_n) (framing_error |-> !rx_commit));
    a_uart_3: assert property (@(posedge clk) disable iff (!rst_n) (fifo_write |-> (!fifo_full || fifo_read)));
  end endgenerate
endmodule
