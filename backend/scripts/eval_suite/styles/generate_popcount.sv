// generate-for inside the body; wide expression width in the header.
module popcount16 (
  input  logic [15:0] x,
  output logic [4:0]  cnt
);
  logic [4:0] partial [0:16];
  assign partial[0] = 5'd0;
  genvar i;
  generate
    for (i = 0; i < 16; i = i + 1) begin : g_sum
      assign partial[i+1] = partial[i] + {4'd0, x[i]};
    end
  endgenerate
  assign cnt = partial[16];
endmodule
