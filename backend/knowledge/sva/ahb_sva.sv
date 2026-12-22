// AHB SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module ahb_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic hready, transfer_commit, data_phase_valid, input logic [31:0] haddr, data_phase_addr, input logic hwrite, data_phase_write, input logic [2:0] hsize, data_phase_size, input logic [2:0] hburst, input logic [1:0] htrans
);
  generate if (ENABLE) begin : g_assertions
    a_ahb_1: assert property (@(posedge clk) disable iff (!rst_n) (!hready |=> $stable({haddr,hwrite,hsize,hburst,htrans})));
    a_ahb_2: assert property (@(posedge clk) disable iff (!rst_n) (!hready |=> $stable({data_phase_addr,data_phase_write,data_phase_size})));
    a_ahb_3: assert property (@(posedge clk) disable iff (!rst_n) (transfer_commit |-> data_phase_valid));
  end endgenerate
endmodule
