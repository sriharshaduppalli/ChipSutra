// Interface/modport-typed port: ChipSutra must refuse rather than invent bus_if.
module if_user (
  input logic clk,
  input logic rst_n,
  bus_if.slave bus
);
  always_ff @(posedge clk) if (bus.valid) bus.ready <= 1'b1;
endmodule
