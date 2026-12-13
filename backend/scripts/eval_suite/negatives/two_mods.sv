// Two modules. The bench is for the first module only.
module alpha (
  input  wire clk,
  output reg  q
);
  always @(posedge clk) q <= ~q;
endmodule

module beta (
  input  wire clk,
  output reg  q
);
  always @(posedge clk) q <= 1'b0;
endmodule
