// Top wrapper first, leaf second: the wrapper is benched, the leaf is not.
module reg_top (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       we,
  input  logic [7:0] wdata,
  output logic [7:0] rdata
);
  reg_leaf u_leaf (.clk(clk), .rst_n(rst_n), .we(we), .d(wdata), .q(rdata));
endmodule

module reg_leaf (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       we,
  input  logic [7:0] d,
  output logic [7:0] q
);
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) q <= '0; else if (we) q <= d;
endmodule
