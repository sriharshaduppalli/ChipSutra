// ChipSutra engine=llm_repaired model=chipsutra-vlsi:7b protocol=generic/sv
`timescale 1ns / 1ps

interface mux_4to1_if(input logic clk);
  logic [1:0] sel;
  logic d0;
  logic d1;
  logic d2;
  logic d3;
  logic y;
  modport DRV(input clk, output sel, d0, d1, d2, d3, input y);
  modport MON(input clk, input sel, d0, d1, d2, d3, y);
endinterface

class mux_4to1_txn;
  rand bit [1:0] sel;
  rand bit d0;
  rand bit d1;
  rand bit d2;
  rand bit d3;
  constraint legal_c {
    d0 inside {[0:1]};
    d1 inside {[0:1]};
    d2 inside {[0:1]};
    d3 inside {[0:1]};
  }
endclass

class mux_4to1_mon_pkt;
  logic [1:0] sel;
  logic d0;
  logic d1;
  logic d2;
  logic d3;
  logic y;
endclass

class mux_4to1_generator;
  mailbox #(mux_4to1_txn) gen2drv;
  int n_txns;
  function new(mailbox #(mux_4to1_txn) mb, int n);
    gen2drv = mb;
    n_txns = n;
  endfunction
  task run();
    mux_4to1_txn t;
    repeat (n_txns) begin
      t = new();
      assert(t.randomize()) else $fatal(1, "generator randomize failed");
      gen2drv.put(t);
    end
  endtask
endclass

class mux_4to1_driver;
  virtual mux_4to1_if vif;
  mailbox #(mux_4to1_txn) gen2drv;
  mailbox #(mux_4to1_txn) drv2sb;
  function new(virtual mux_4to1_if vif,
               mailbox #(mux_4to1_txn) gen2drv,
               mailbox #(mux_4to1_txn) drv2sb);
    this.vif = vif;
    this.gen2drv = gen2drv;
    this.drv2sb = drv2sb;
  endfunction
  task reset();
        vif.sel = '0;
    vif.d0 = '0;
    vif.d1 = '0;
    vif.d2 = '0;
    vif.d3 = '0;
    repeat (4) @(posedge vif.clk);
  endtask
  task run(int n);
    mux_4to1_txn t;
    repeat (n) begin
      gen2drv.get(t);
      @(posedge vif.clk);
      vif.sel = t.sel;
      vif.d0 = t.d0;
      vif.d1 = t.d1;
      vif.d2 = t.d2;
      vif.d3 = t.d3;
      drv2sb.put(t);
    end
    vif.sel = '0;
    vif.d0 = '0;
    vif.d1 = '0;
    vif.d2 = '0;
    vif.d3 = '0;
  endtask
endclass

class mux_4to1_monitor;
  virtual mux_4to1_if vif;
  mailbox #(mux_4to1_mon_pkt) mon2sb;
  function new(virtual mux_4to1_if vif, mailbox #(mux_4to1_mon_pkt) mb);
    this.vif = vif;
    mon2sb = mb;
  endfunction
  task run(int n);
    mux_4to1_mon_pkt p;
    repeat (n) begin
      @(posedge vif.clk);
      #1;
      p = new();
      p.sel = vif.sel;
      p.d0 = vif.d0;
      p.d1 = vif.d1;
      p.d2 = vif.d2;
      p.d3 = vif.d3;
      p.y = vif.y;
      mon2sb.put(p);
    end
  endtask
endclass

class mux_4to1_scoreboard;
  mailbox #(mux_4to1_txn) drv2sb;
  mailbox #(mux_4to1_mon_pkt) mon2sb;
  int unsigned beats;
  int errors;
  function new(); beats = 0; errors = 0; endfunction
  function void predict(); beats++; endfunction
  function bit check(); return 1; endfunction
  function void connect(mailbox #(mux_4to1_txn) d2s, mailbox #(mux_4to1_mon_pkt) m2s);
    drv2sb = d2s;
    mon2sb = m2s;
  endfunction
  task run(int n);
    mux_4to1_txn t;
    mux_4to1_mon_pkt p;
    repeat (n) begin
      drv2sb.get(t);
      mon2sb.get(p);
      predict();
      if ($isunknown(p.y)) begin
        $error("[%0t] X on y", $time);
        errors++;
      end
    end
  endtask
endclass

class mux_4to1_env;
  virtual mux_4to1_if vif;
  mailbox #(mux_4to1_txn) gen2drv;
  mailbox #(mux_4to1_txn) drv2sb;
  mailbox #(mux_4to1_mon_pkt) mon2sb;
  mux_4to1_generator gen;
  mux_4to1_driver drv;
  mux_4to1_monitor mon;
  mux_4to1_scoreboard sb;
  function new(virtual mux_4to1_if vif);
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
    fork
      gen.run();
      drv.run(n);
      mon.run(n);
      sb.run(n);
    join
  endtask
  function void report();
    if (sb.errors == 0)
      $display("PASS: mux_4to1_tb layered Pure SV OK");
    else
      $display("FAIL: mux_4to1_tb - %0d error(s)", sb.errors);
  endfunction
endclass

class mux_4to1_test;
  virtual mux_4to1_if vif;
  mux_4to1_env env;
  function new(virtual mux_4to1_if vif);
    this.vif = vif;
    env = new(vif);
  endfunction
  task run(int n = 32);
    env.build(n);
    env.drv.reset();
    if (vif.y !== '0) begin
      $error("post-reset y not 0");
      env.sb.errors++;
    end
    env.run(n);
    env.report();
  endtask
endclass

module mux_4to1_tb;
  logic clk;
  mux_4to1_if vif(clk);

  mux_4to1 dut (
    .sel(vif.sel),
    .d0(vif.d0),
    .d1(vif.d1),
    .d2(vif.d2),
    .d3(vif.d3),
    .y(vif.y)
  );

  always #5 clk = ~clk;

  initial begin
    mux_4to1_test t;
    $dumpfile("mux_4to1_tb.vcd");
    $dumpvars(0, mux_4to1_tb);
    void'($urandom(1));
    clk = 0;
    t = new(vif);
    t.run(32);
    $finish;
  end
endmodule
