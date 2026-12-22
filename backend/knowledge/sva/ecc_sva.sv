// ECC SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module ecc_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic decode_valid, syndrome_zero, correctable_error, uncorrectable_error, error_report, input logic [63:0] decoded_data, encoded_data_payload, reference_corrected_data
);
  generate if (ENABLE) begin : g_assertions
    a_ecc_1: assert property (@(posedge clk) disable iff (!rst_n) (decode_valid && syndrome_zero |-> (decoded_data == encoded_data_payload)));
    a_ecc_2: assert property (@(posedge clk) disable iff (!rst_n) (decode_valid && correctable_error |-> (decoded_data == reference_corrected_data)));
    a_ecc_3: assert property (@(posedge clk) disable iff (!rst_n) (decode_valid && uncorrectable_error |-> error_report));
    a_ecc_4: assert property (@(posedge clk) disable iff (!rst_n) (decode_valid |-> !(correctable_error && uncorrectable_error)));
  end endgenerate
endmodule
