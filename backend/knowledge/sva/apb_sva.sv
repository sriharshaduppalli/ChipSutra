// APB SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module apb_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic psel, penable, pready, pwrite, write_commit, input logic [31:0] paddr, pwdata, input logic [3:0] pstrb
);
  generate if (ENABLE) begin : g_assertions
    a_apb_1: assert property (@(posedge clk) disable iff (!rst_n) (penable |-> psel));
    a_apb_2: assert property (@(posedge clk) disable iff (!rst_n) (psel && penable && !pready |=> psel && penable && $stable({paddr,pwrite,pwdata,pstrb})));
    a_apb_3: assert property (@(posedge clk) disable iff (!rst_n) (write_commit |-> (psel && penable && pready && pwrite)));
    a_apb_4: assert property (@(posedge clk) disable iff (!rst_n) (psel && !penable |=> psel && penable));
  end endgenerate
endmodule
