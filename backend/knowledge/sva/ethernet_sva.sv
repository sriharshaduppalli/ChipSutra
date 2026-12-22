// ETHERNET SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module ethernet_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic frame_end, frame_active, frame_check_done, tx_valid, tx_ready, tx_last, input logic [31:0] crc_result, crc_reference, tx_data, input logic [3:0] tx_keep
);
  generate if (ENABLE) begin : g_assertions
    a_ethernet_1: assert property (@(posedge clk) disable iff (!rst_n) (frame_end |-> frame_active));
    a_ethernet_2: assert property (@(posedge clk) disable iff (!rst_n) (frame_check_done |-> (crc_result == crc_reference)));
    a_ethernet_3: assert property (@(posedge clk) disable iff (!rst_n) (tx_valid && !tx_ready |=> tx_valid && $stable({tx_data,tx_last,tx_keep})));
  end endgenerate
endmodule
