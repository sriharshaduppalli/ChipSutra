// Verilog-1995 style: non-ANSI header, declarations after the port list.
module legacy_counter(clk, rst, en, q);
  input clk;
  input rst;
  input en;
  output [7:0] q;
  reg [7:0] q;
  always @(posedge clk or posedge rst)
    if (rst) q <= 8'd0;
    else if (en) q <= q + 8'd1;
endmodule
