// Bidirectional pad: inout port with tristate drive.
module io_pad (
  input  logic oe,
  input  logic dout,
  output logic din,
  inout  wire  pad
);
  assign pad = oe ? dout : 1'bz;
  assign din = pad;
endmodule
