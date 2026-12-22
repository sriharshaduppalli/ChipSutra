// GPIO SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module gpio_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic rise_detect, irq_enable, pending, clear, irq_ack, irq_out, input logic [31:0] pending_vec, enable_vec
);
  generate if (ENABLE) begin : g_assertions
    a_gpio_1: assert property (@(posedge clk) disable iff (!rst_n) (rise_detect && irq_enable |=> pending));
    a_gpio_2: assert property (@(posedge clk) disable iff (!rst_n) (pending && !clear && !irq_ack |=> pending));
    a_gpio_3: assert property (@(posedge clk) disable iff (!rst_n) (irq_out == (|(pending_vec & enable_vec))));
  end endgenerate
endmodule
