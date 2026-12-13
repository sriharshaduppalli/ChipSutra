// User typedef ports: width comes from the typedef, not the port line.
typedef logic [7:0] byte_t;
typedef logic signed [15:0] sample_t;

module typed_mac (
  input  logic    clk,
  input  logic    rst_n,
  input  byte_t   a,
  input  byte_t   b,
  output sample_t acc
);
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) acc <= '0;
    else        acc <= acc + sample_t'(a) * sample_t'(b);
endmodule
