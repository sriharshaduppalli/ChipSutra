// INTERRUPT SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module interrupt_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic pending, clear_pending, irq_event, irq_valid, irq_any, input logic [4:0] irq_id, input logic [31:0] eligible_irq
);
  generate if (ENABLE) begin : g_assertions
    a_interrupt_1: assert property (@(posedge clk) disable iff (!rst_n) (pending && !clear_pending |=> pending));
    a_interrupt_2: assert property (@(posedge clk) disable iff (!rst_n) (irq_valid |-> eligible_irq[irq_id]));
    a_interrupt_3: assert property (@(posedge clk) disable iff (!rst_n) (irq_any == (|eligible_irq)));
    // Event-dominant priority when event and clear coincide (adapt for clear-dominant designs):
    a_interrupt_4_event_prio: assert property (@(posedge clk) disable iff (!rst_n) (irq_event && clear_pending |=> pending));
  end endgenerate
endmodule
