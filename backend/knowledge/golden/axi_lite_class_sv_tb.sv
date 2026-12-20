// Gold reference: layered Pure SV AXI4-Lite TB (IF/gen/drv/mon/sb/env/test)
// ChipSutra eval gold — NOT UVM; race-free handshakes + timeout guards + covergroup
`timescale 1ns / 1ps

interface axi_lite_if(input logic aclk);
  logic        aresetn;
  logic [3:0]  s_axi_awaddr;
  logic [2:0]  s_axi_awprot;
  logic        s_axi_awvalid;
  logic        s_axi_awready;
  logic [31:0] s_axi_wdata;
  logic [3:0]  s_axi_wstrb;
  logic        s_axi_wvalid;
  logic        s_axi_wready;
  logic [1:0]  s_axi_bresp;
  logic        s_axi_bvalid;
  logic        s_axi_bready;
  logic [3:0]  s_axi_araddr;
  logic [2:0]  s_axi_arprot;
  logic        s_axi_arvalid;
  logic        s_axi_arready;
  logic [31:0] s_axi_rdata;
  logic [1:0]  s_axi_rresp;
  logic        s_axi_rvalid;
  logic        s_axi_rready;
endinterface

class axi_lite_txn;
  rand bit [1:0]  sel;
  rand bit [31:0] data;
  constraint legal_c { sel inside {[0:3]}; }
endclass

class axi_lite_mon_pkt;
  bit [1:0]    sel;
  logic [31:0] wdata;
  logic [1:0]  bresp;
  logic [31:0] rdata;
  logic [1:0]  rresp;
  bit          timed_out;
endclass

class axi_lite_generator;
  mailbox #(axi_lite_txn) gen2drv;
  int n_txns;
  function new(mailbox #(axi_lite_txn) mb, int n);
    gen2drv = mb;
    n_txns = n;
  endfunction
  task run();
    axi_lite_txn t;
    repeat (n_txns) begin
      t = new();
      assert(t.randomize()) else $fatal(1, "axi randomize failed");
      gen2drv.put(t);
    end
  endtask
endclass

class axi_lite_driver;
  virtual axi_lite_if vif;
  mailbox #(axi_lite_txn) gen2drv;
  mailbox #(axi_lite_txn) drv2sb;
  function new(virtual axi_lite_if vif,
               mailbox #(axi_lite_txn) gen2drv,
               mailbox #(axi_lite_txn) drv2sb);
    this.vif = vif;
    this.gen2drv = gen2drv;
    this.drv2sb = drv2sb;
  endfunction
  task reset();
    vif.aresetn = 1'b0;
    vif.s_axi_awaddr = '0; vif.s_axi_awprot = '0; vif.s_axi_awvalid = 1'b0;
    vif.s_axi_wdata = '0; vif.s_axi_wstrb = 4'hF; vif.s_axi_wvalid = 1'b0;
    vif.s_axi_bready = 1'b0;
    vif.s_axi_araddr = '0; vif.s_axi_arprot = '0; vif.s_axi_arvalid = 1'b0;
    vif.s_axi_rready = 1'b0;
    repeat (4) @(posedge vif.aclk);
    vif.aresetn = 1'b1;
    @(posedge vif.aclk);
    #1;
  endtask
  task axi_write_read(axi_lite_txn t, output axi_lite_mon_pkt pkt);
    int timeout;
    pkt = new();
    pkt.sel = t.sel;
    pkt.wdata = t.data;
    pkt.timed_out = 1'b0;
    @(negedge vif.aclk);
    vif.s_axi_awaddr = {t.sel, 2'b00};
    vif.s_axi_wdata = t.data;
    vif.s_axi_wstrb = 4'hF;
    vif.s_axi_awvalid = 1'b1;
    vif.s_axi_wvalid = 1'b1;
    timeout = 0;
    @(posedge vif.aclk);
    while (!(vif.s_axi_awready && vif.s_axi_wready) && timeout < 40) begin
      @(posedge vif.aclk);
      timeout = timeout + 1;
    end
    if (!(vif.s_axi_awready && vif.s_axi_wready)) pkt.timed_out = 1'b1;
    @(negedge vif.aclk);
    vif.s_axi_awvalid = 1'b0;
    vif.s_axi_wvalid = 1'b0;
    vif.s_axi_bready = 1'b1;
    timeout = 0;
    @(posedge vif.aclk);
    while (!vif.s_axi_bvalid && timeout < 40) begin
      @(posedge vif.aclk);
      timeout = timeout + 1;
    end
    if (!vif.s_axi_bvalid) pkt.timed_out = 1'b1;
    pkt.bresp = vif.s_axi_bresp;
    @(negedge vif.aclk);
    vif.s_axi_bready = 1'b0;
    vif.s_axi_araddr = {t.sel, 2'b00};
    vif.s_axi_arvalid = 1'b1;
    timeout = 0;
    @(posedge vif.aclk);
    while (!vif.s_axi_arready && timeout < 40) begin
      @(posedge vif.aclk);
      timeout = timeout + 1;
    end
    if (!vif.s_axi_arready) pkt.timed_out = 1'b1;
    @(negedge vif.aclk);
    vif.s_axi_arvalid = 1'b0;
    vif.s_axi_rready = 1'b1;
    timeout = 0;
    @(posedge vif.aclk);
    while (!vif.s_axi_rvalid && timeout < 40) begin
      @(posedge vif.aclk);
      timeout = timeout + 1;
    end
    if (!vif.s_axi_rvalid) pkt.timed_out = 1'b1;
    pkt.rdata = vif.s_axi_rdata;
    pkt.rresp = vif.s_axi_rresp;
    @(negedge vif.aclk);
    vif.s_axi_rready = 1'b0;
  endtask
endclass

class axi_lite_monitor;
  virtual axi_lite_if vif;
  mailbox #(axi_lite_mon_pkt) mon2sb;
  function new(virtual axi_lite_if vif, mailbox #(axi_lite_mon_pkt) mb);
    this.vif = vif;
    mon2sb = mb;
  endfunction
  task publish(axi_lite_mon_pkt pkt);
    mon2sb.put(pkt);
  endtask
endclass

class axi_lite_scoreboard;
  mailbox #(axi_lite_txn) drv2sb;
  mailbox #(axi_lite_mon_pkt) mon2sb;
  logic [31:0] model_reg [0:3];
  int errors;
  function new();
    errors = 0;
    for (int k = 0; k < 4; k++) model_reg[k] = '0;
  endfunction
  function void connect(mailbox #(axi_lite_txn) d2s, mailbox #(axi_lite_mon_pkt) m2s);
    drv2sb = d2s;
    mon2sb = m2s;
  endfunction
  function void predict(bit [1:0] sel, logic [31:0] data);
    model_reg[sel] = data;
  endfunction
  function bit check(axi_lite_mon_pkt p);
    if (p.timed_out) return 1'b0;
    if (p.bresp !== 2'b00 || p.rresp !== 2'b00) return 1'b0;
    return (p.rdata === model_reg[p.sel]);
  endfunction
  task step_one();
    axi_lite_txn t;
    axi_lite_mon_pkt p;
    drv2sb.get(t);
    mon2sb.get(p);
    predict(t.sel, t.data);
    if (!check(p)) begin
      $error("[%0t] AXI mismatch sel=%0d got=%0h exp=%0h bresp=%0b rresp=%0b",
             $time, p.sel, p.rdata, model_reg[p.sel], p.bresp, p.rresp);
      errors++;
    end
  endtask
endclass

class axi_lite_env;
  virtual axi_lite_if vif;
  mailbox #(axi_lite_txn) gen2drv;
  mailbox #(axi_lite_txn) drv2sb;
  mailbox #(axi_lite_mon_pkt) mon2sb;
  axi_lite_generator gen;
  axi_lite_driver drv;
  axi_lite_monitor mon;
  axi_lite_scoreboard sb;
  function new(virtual axi_lite_if vif);
    this.vif = vif;
  endfunction
  function void build(int n);
    gen2drv = new();
    drv2sb = new();
    mon2sb = new();
    gen = new(gen2drv, n);
    drv = new(vif, gen2drv, drv2sb);
    mon = new(vif, mon2sb);
    sb = new();
    sb.connect(drv2sb, mon2sb);
  endfunction
  task run(int n);
    axi_lite_txn t;
    axi_lite_mon_pkt pkt;
    gen.run();
    repeat (n) begin
      gen2drv.get(t);
      drv.axi_write_read(t, pkt);
      drv2sb.put(t);
      mon.publish(pkt);
      sb.step_one();
    end
  endtask
  function void report();
    if (sb.errors == 0)
      $display("PASS: axi_lite_class_sv_tb OK");
    else
      $display("FAIL: axi_lite_class_sv_tb - %0d error(s)", sb.errors);
  endfunction
endclass

class axi_lite_test;
  virtual axi_lite_if vif;
  axi_lite_env env;
  function new(virtual axi_lite_if vif);
    this.vif = vif;
    env = new(vif);
  endfunction
  task run(int n = 16);
    env.build(n);
    env.drv.reset();
    if (vif.s_axi_bvalid !== 1'b0 || vif.s_axi_rvalid !== 1'b0) begin
      $error("[%0t] response channel not idle after reset", $time);
      env.sb.errors++;
    end
    env.run(n);
    env.report();
  endtask
endclass

module axi_lite_class_sv_tb;
  logic aclk;
  axi_lite_if vif(aclk);

  axi_lite_slave dut (
    .aclk(aclk), .aresetn(vif.aresetn),
    .s_axi_awaddr(vif.s_axi_awaddr), .s_axi_awprot(vif.s_axi_awprot),
    .s_axi_awvalid(vif.s_axi_awvalid), .s_axi_awready(vif.s_axi_awready),
    .s_axi_wdata(vif.s_axi_wdata), .s_axi_wstrb(vif.s_axi_wstrb),
    .s_axi_wvalid(vif.s_axi_wvalid), .s_axi_wready(vif.s_axi_wready),
    .s_axi_bresp(vif.s_axi_bresp), .s_axi_bvalid(vif.s_axi_bvalid), .s_axi_bready(vif.s_axi_bready),
    .s_axi_araddr(vif.s_axi_araddr), .s_axi_arprot(vif.s_axi_arprot),
    .s_axi_arvalid(vif.s_axi_arvalid), .s_axi_arready(vif.s_axi_arready),
    .s_axi_rdata(vif.s_axi_rdata), .s_axi_rresp(vif.s_axi_rresp),
    .s_axi_rvalid(vif.s_axi_rvalid), .s_axi_rready(vif.s_axi_rready)
  );

  always #5 aclk = ~aclk;

`ifndef VERILATOR
  covergroup cg_axi_lite @(posedge aclk iff vif.aresetn);
    cp_aw: coverpoint vif.s_axi_awaddr[3:2] iff (vif.s_axi_awvalid && vif.s_axi_awready);
    cp_ar: coverpoint vif.s_axi_araddr[3:2] iff (vif.s_axi_arvalid && vif.s_axi_arready);
    cp_strb: coverpoint vif.s_axi_wstrb iff (vif.s_axi_wvalid && vif.s_axi_wready);
  endgroup
  cg_axi_lite cg = new();
`endif

  initial begin
    axi_lite_test t;
    $dumpfile("axi_lite_class_sv_tb.vcd");
    $dumpvars(0, axi_lite_class_sv_tb);
    void'($urandom(1));
    aclk = 1'b0;
    t = new(vif);
    t.run(16);
    $finish;
  end
endmodule
