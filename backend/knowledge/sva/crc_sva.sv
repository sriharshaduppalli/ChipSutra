// CRC SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module crc_sva #(parameter logic [31:0] CRC_INIT_VALUE = 32'hFFFFFFFF, parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic data_accept, crc_init, crc_done, input logic [31:0] crc_state, crc_result, reference_crc
);
  generate if (ENABLE) begin : g_assertions
    a_crc_1: assert property (@(posedge clk) disable iff (!rst_n) (!data_accept && !crc_init |=> $stable(crc_state)));
    a_crc_2: assert property (@(posedge clk) disable iff (!rst_n) (crc_done |-> (crc_result == reference_crc)));
    a_crc_3: assert property (@(posedge clk) disable iff (!rst_n) (crc_init |=> (crc_state == CRC_INIT_VALUE)));
  end endgenerate
endmodule
