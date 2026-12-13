module gray2bin4 (
  input  wire [3:0] gray,
  output wire [3:0] bin
);
  // One assign. A bin[i] = bin[i+1] ^ gray[i] chain collapses under Verilator.
  assign bin = {
    gray[3],
    gray[3] ^ gray[2],
    gray[3] ^ gray[2] ^ gray[1],
    gray[3] ^ gray[2] ^ gray[1] ^ gray[0]
  };
endmodule
