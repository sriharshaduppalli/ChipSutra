// Two clocks, two resets: a 2FF synchroniser from clk_a to clk_b.
module two_clock_sync (
  input  logic clk_a,
  input  logic rst_a_n,
  input  logic clk_b,
  input  logic rst_b_n,
  input  logic d,
  output logic q
);
  logic d_a, m1, m2;
  always_ff @(posedge clk_a or negedge rst_a_n)
    if (!rst_a_n) d_a <= 1'b0; else d_a <= d;
  always_ff @(posedge clk_b or negedge rst_b_n)
    if (!rst_b_n) begin m1 <= 1'b0; m2 <= 1'b0; end
    else begin m1 <= d_a; m2 <= m1; end
  assign q = m2;
endmodule
