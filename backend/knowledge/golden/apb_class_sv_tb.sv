// Gold reference: layered Pure SV APB TB (IF/gen/drv/mon/sb/env/test)
// ChipSutra eval gold — NOT UVM; SETUP->ACCESS + PREADY timeout + model_reg + covergroup
`timescale 1ns / 1ps

interface apb_regs_if(input logic PCLK);
  logic        PRESETn;
  logic        PSEL;
  logic        PENABLE;
  logic        PWRITE;
  logic [7:0]  PADDR;
  logic [31:0] PWDATA;
  logic [31:0] PRDATA;
  logic        PREADY;
endinterface

class apb_regs_txn;
  rand bit [1:0]  sel;
  rand bit [31:0] data;
  constraint legal_c { sel inside {[0:3]}; }
endclass

class apb_regs_mon_pkt;
  bit [1:0]    sel;
  logic [31:0] rdata;
  bit          timed_out;
endclass

class apb_regs_generator;
  mailbox #(apb_regs_txn) gen2drv;
  int n_txns;
  function new(mailbox #(apb_regs_txn) mb, int n);
    gen2drv = mb;
    n_txns = n;
  endfunction
  task run();
    apb_regs_txn t;
    repeat (n_txns) begin
      t = new();
      assert(t.randomize()) else $fatal(1, "apb randomize failed");
      gen2drv.put(t);
    end
  endtask
endclass

class apb_regs_driver;
  virtual apb_regs_if vif;
  mailbox #(apb_regs_txn) gen2drv;
  mailbox #(apb_regs_txn) drv2sb;
  function new(virtual apb_regs_if vif,
               mailbox #(apb_regs_txn) gen2drv,
               mailbox #(apb_regs_txn) drv2sb);
    this.vif = vif;
    this.gen2drv = gen2drv;
    this.drv2sb = drv2sb;
  endfunction
  task reset();
    vif.PRESETn = 1'b0;
    vif.PSEL = 1'b0;
    vif.PENABLE = 1'b0;
    vif.PWRITE = 1'b0;
    vif.PADDR = '0;
    vif.PWDATA = '0;
    repeat (4) @(posedge vif.PCLK);
    vif.PRESETn = 1'b1;
    @(posedge vif.PCLK);
    #1;
  endtask
  task apb_write_read(apb_regs_txn t, output apb_regs_mon_pkt pkt);
    int timeout;
    pkt = new();
    pkt.sel = t.sel;
    pkt.timed_out = 1'b0;
    // SETUP write
    @(negedge vif.PCLK);
    vif.PADDR = {4'h0, t.sel, 2'b00};
    vif.PWDATA = t.data;
    vif.PWRITE = 1'b1;
    vif.PSEL = 1'b1;
    vif.PENABLE = 1'b0;
    @(posedge vif.PCLK);
    // ACCESS write
    @(negedge vif.PCLK);
    vif.PENABLE = 1'b1;
    timeout = 0;
    @(posedge vif.PCLK);
    while (!vif.PREADY && timeout < 40) begin
      @(posedge vif.PCLK);
      timeout++;
    end
    if (!vif.PREADY) pkt.timed_out = 1'b1;
    @(negedge vif.PCLK);
    vif.PSEL = 1'b0;
    vif.PENABLE = 1'b0;
    vif.PWRITE = 1'b0;
    // SETUP read
    @(negedge vif.PCLK);
    vif.PADDR = {4'h0, t.sel, 2'b00};
    vif.PWRITE = 1'b0;
    vif.PSEL = 1'b1;
    vif.PENABLE = 1'b0;
    @(posedge vif.PCLK);
    // ACCESS read
    @(negedge vif.PCLK);
    vif.PENABLE = 1'b1;
    timeout = 0;
    @(posedge vif.PCLK);
    while (!vif.PREADY && timeout < 40) begin
      @(posedge vif.PCLK);
      timeout++;
    end
    if (!vif.PREADY) pkt.timed_out = 1'b1;
    #1;
    pkt.rdata = vif.PRDATA;
    @(negedge vif.PCLK);
    vif.PSEL = 1'b0;
    vif.PENABLE = 1'b0;
  endtask
endclass

class apb_regs_monitor;
  virtual apb_regs_if vif;
  mailbox #(apb_regs_mon_pkt) mon2sb;
  function new(virtual apb_regs_if vif, mailbox #(apb_regs_mon_pkt) mb);
    this.vif = vif;
    mon2sb = mb;
  endfunction
  task publish(apb_regs_mon_pkt pkt);
    mon2sb.put(pkt);
  endtask
endclass

class apb_regs_scoreboard;
  mailbox #(apb_regs_txn) drv2sb;
  mailbox #(apb_regs_mon_pkt) mon2sb;
  logic [31:0] model_reg [0:3];
  int errors;
  function new();
    errors = 0;
    for (int k = 0; k < 4; k++) model_reg[k] = '0;
  endfunction
  function void connect(mailbox #(apb_regs_txn) d2s, mailbox #(apb_regs_mon_pkt) m2s);
    drv2sb = d2s;
    mon2sb = m2s;
  endfunction
  function void predict(bit [1:0] sel, logic [31:0] data);
    model_reg[sel] = data;
  endfunction
  function bit check(apb_regs_mon_pkt p);
    if (p.timed_out) return 1'b0;
    return (p.rdata === model_reg[p.sel]);
  endfunction
  task step_one();
    apb_regs_txn t;
    apb_regs_mon_pkt p;
    drv2sb.get(t);
    mon2sb.get(p);
    predict(t.sel, t.data);
    if (!check(p)) begin
      $error("[%0t] APB mismatch sel=%0d got=%0h exp=%0h", $time, p.sel, p.rdata, model_reg[p.sel]);
      errors++;
    end
  endtask
endclass

class apb_regs_env;
  virtual apb_regs_if vif;
  mailbox #(apb_regs_txn) gen2drv;
  mailbox #(apb_regs_txn) drv2sb;
  mailbox #(apb_regs_mon_pkt) mon2sb;
  apb_regs_generator gen;
  apb_regs_driver drv;
  apb_regs_monitor mon;
  apb_regs_scoreboard sb;
  function new(virtual apb_regs_if vif);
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
    apb_regs_txn t;
    apb_regs_mon_pkt pkt;
    gen.run();
    repeat (n) begin
      gen2drv.get(t);
      drv.apb_write_read(t, pkt);
      drv2sb.put(t);
      mon.publish(pkt);
      sb.step_one();
    end
  endtask
  function void report();
    if (sb.errors == 0)
      $display("PASS: apb_class_sv_tb OK");
    else
      $display("FAIL: apb_class_sv_tb - %0d error(s)", sb.errors);
  endfunction
endclass

class apb_regs_test;
  virtual apb_regs_if vif;
  apb_regs_env env;
  function new(virtual apb_regs_if vif);
    this.vif = vif;
    env = new(vif);
  endfunction
  task run(int n = 16);
    env.build(n);
    env.drv.reset();
    if (vif.PRDATA !== '0) begin
      $error("post-reset PRDATA not 0");
      env.sb.errors++;
    end
    env.run(n);
    env.report();
  endtask
endclass

module apb_class_sv_tb;
  logic PCLK;
  apb_regs_if vif(PCLK);

  apb_regs dut (
    .PCLK(PCLK),
    .PRESETn(vif.PRESETn),
    .PSEL(vif.PSEL),
    .PENABLE(vif.PENABLE),
    .PWRITE(vif.PWRITE),
    .PADDR(vif.PADDR),
    .PWDATA(vif.PWDATA),
    .PRDATA(vif.PRDATA),
    .PREADY(vif.PREADY)
  );

  always #5 PCLK = ~PCLK;

`ifndef VERILATOR
  covergroup cg_apb @(posedge PCLK iff vif.PRESETn);
    cp_sel: coverpoint vif.PADDR[3:2] iff (vif.PSEL && vif.PENABLE && vif.PREADY);
    cp_wr:  coverpoint vif.PWRITE iff (vif.PSEL && vif.PENABLE && vif.PREADY);
    cx_rw:  cross cp_sel, cp_wr;
  endgroup
  cg_apb cg = new();
`endif

  initial begin
    apb_regs_test t;
    $dumpfile("apb_class_sv_tb.vcd");
    $dumpvars(0, apb_class_sv_tb);
    void'($urandom(1));
    PCLK = 1'b0;
    t = new(vif);
    t.run(16);
    $finish;
  end
endmodule
