// DMA SVA checker: bind/connect monitor signals to DUT.
// Assumptions and latency must be reviewed against the IP contract.
module dma_sva #(parameter bit ENABLE = 1'b1) (
    input logic clk, rst_n,
    input logic done, abort_active, new_request_issue, error, input logic [31:0] issued_count, completed_count, outstanding_count, bytes_completed, programmed_bytes
);
  generate if (ENABLE) begin : g_assertions
    a_dma_1: assert property (@(posedge clk) disable iff (!rst_n) (completed_count <= issued_count));
    a_dma_2: assert property (@(posedge clk) disable iff (!rst_n) (done && !error |-> (outstanding_count == 0 && bytes_completed == programmed_bytes)));
    a_dma_3: assert property (@(posedge clk) disable iff (!rst_n) (abort_active |-> !new_request_issue));
  end endgenerate
endmodule
