// No port-matched golden: xor of two data buses. A sim PASS is unproven.
module unknown_box (
  input  wire       clk,
  input  wire       rst_n,
  input  wire [7:0] a,
  input  wire [7:0] b,
  output reg  [7:0] y
);
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) y <= 8'h0;
    else        y <= a ^ b;
  end
endmodule
