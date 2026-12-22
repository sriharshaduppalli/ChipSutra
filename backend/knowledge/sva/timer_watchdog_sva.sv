// TIMER_WATCHDOG SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module timer_watchdog_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic timer_enable, timer_reload, timer_clear, prescaler_tick, watchdog_expired, watchdog_reset_req, input logic [31:0] timer_count
);
  generate if (ENABLE) begin : g_assertions
    a_timer_watchdog_1: assert property (@(posedge clk) disable iff (!rst_n) (!timer_enable && !timer_reload && !timer_clear |=> $stable(timer_count)));
    a_timer_watchdog_2: assert property (@(posedge clk) disable iff (!rst_n) (timer_enable && prescaler_tick && !timer_reload && !timer_clear |=> timer_count == ($past(timer_count) + 32'd1)));
    a_timer_watchdog_3: assert property (@(posedge clk) disable iff (!rst_n) (watchdog_expired |=> watchdog_reset_req));
  end endgenerate
endmodule
