// Unpacked array port: not drivable by the flat-vector bench yet, so refuse honestly.
module mem_bank (
  input  logic       clk,
  input  logic [7:0] data [0:3],
  output logic [9:0] sum
);
  always_ff @(posedge clk) sum <= data[0] + data[1] + data[2] + data[3];
endmodule
