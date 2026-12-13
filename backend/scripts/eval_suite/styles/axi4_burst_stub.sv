// AXI4 with burst pins: must be labelled as needing user VIP, never a fake golden.
module axi4_burst_slave (
  input  logic        aclk,
  input  logic        aresetn,
  input  logic [31:0] awaddr,
  input  logic [7:0]  awlen,
  input  logic [2:0]  awsize,
  input  logic [1:0]  awburst,
  input  logic        awvalid,
  output logic        awready,
  input  logic [31:0] wdata,
  input  logic [3:0]  wstrb,
  input  logic        wlast,
  input  logic        wvalid,
  output logic        wready,
  output logic [1:0]  bresp,
  output logic        bvalid,
  input  logic        bready,
  input  logic [31:0] araddr,
  input  logic [7:0]  arlen,
  input  logic        arvalid,
  output logic        arready,
  output logic [31:0] rdata,
  output logic        rlast,
  output logic        rvalid,
  input  logic        rready
);
  assign awready = 1'b1;
  assign wready  = 1'b1;
  assign arready = 1'b1;
  always_ff @(posedge aclk or negedge aresetn)
    if (!aresetn) begin bvalid <= 1'b0; rvalid <= 1'b0; rdata <= '0; rlast <= 1'b0; bresp <= 2'b00; end
    else begin
      bvalid <= wvalid && wlast;
      rvalid <= arvalid;
      rlast  <= arvalid && (arlen == 8'd0);
      rdata  <= araddr;
    end
endmodule
