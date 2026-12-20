// ChipSutra Pure SV layered class TB for mux_4to1 (combo-safe; no VIF handles)
// Components: interface, generator, driver, monitor, scoreboard, env, test + covergroup
`timescale 1ns / 1ps

interface mux_4to1_if;
  logic [1:0] sel;
  logic       d0;
  logic       d1;
  logic       d2;
  logic       d3;
  logic       y;
endinterface

class mux_4to1_txn;
  rand bit [1:0] sel;
  rand bit d0;
  rand bit d1;
  rand bit d2;
  rand bit d3;
  constraint legal_c {
    sel inside {[0:3]};
  }
endclass

class mux_4to1_mon_pkt;
  logic [1:0] sel;
  logic       d0;
  logic       d1;
  logic       d2;
  logic       d3;
  logic       y;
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
      assert(t.randomize()) else $fatal(1, "mux randomize failed");
      gen2drv.put(t);
    end
  endtask
endclass

class mux_4to1_driver;
  mailbox #(mux_4to1_txn) gen2drv;
  mailbox #(mux_4to1_txn) drv2sb;
  function new(mailbox #(mux_4to1_txn) gen2drv, mailbox #(mux_4to1_txn) drv2sb);
    this.gen2drv = gen2drv;
    this.drv2sb = drv2sb;
  endfunction
  task run(int n);
    mux_4to1_txn t;
    repeat (n) begin
      gen2drv.get(t);
      mux_4to1_tb.vif.sel = t.sel;
      mux_4to1_tb.vif.d0  = t.d0;
      mux_4to1_tb.vif.d1  = t.d1;
      mux_4to1_tb.vif.d2  = t.d2;
      mux_4to1_tb.vif.d3  = t.d3;
      drv2sb.put(t);
      @(posedge mux_4to1_tb.clk);
    end
  endtask
endclass

class mux_4to1_monitor;
  mailbox #(mux_4to1_mon_pkt) mon2sb;
  function new(mailbox #(mux_4to1_mon_pkt) mb);
    mon2sb = mb;
  endfunction
  task run(int n);
    mux_4to1_mon_pkt p;
    repeat (n) begin
      @(posedge mux_4to1_tb.clk);
      #1;
      p = new();
      p.sel = mux_4to1_tb.vif.sel;
      p.d0  = mux_4to1_tb.vif.d0;
      p.d1  = mux_4to1_tb.vif.d1;
      p.d2  = mux_4to1_tb.vif.d2;
      p.d3  = mux_4to1_tb.vif.d3;
      p.y   = mux_4to1_tb.vif.y;
      mon2sb.put(p);
    end
  endtask
endclass

class mux_4to1_scoreboard;
  mailbox #(mux_4to1_txn) drv2sb;
  mailbox #(mux_4to1_mon_pkt) mon2sb;
  int errors;
  function new();
    errors = 0;
  endfunction
  function void connect(mailbox #(mux_4to1_txn) d2s, mailbox #(mux_4to1_mon_pkt) m2s);
    drv2sb = d2s;
    mon2sb = m2s;
  endfunction
  function bit check(logic [1:0] sel, logic d0, logic d1, logic d2, logic d3, logic y);
    logic exp;
    case (sel)
      0: exp = d0;
      1: exp = d1;
      2: exp = d2;
      3: exp = d3;
      default: exp = '0;
    endcase
    return (y === exp);
  endfunction
  task run(int n);
    mux_4to1_txn t;
    mux_4to1_mon_pkt p;
    repeat (n) begin
      drv2sb.get(t);
      mon2sb.get(p);
      if (!check(p.sel, p.d0, p.d1, p.d2, p.d3, p.y)) begin
        $error("[%0t] mux_4to1 mismatch sel=%0d y=%b", $time, p.sel, p.y);
        errors++;
      end
    end
  endtask
endclass

class mux_4to1_env;
  mailbox #(mux_4to1_txn) gen2drv;
  mailbox #(mux_4to1_txn) drv2sb;
  mailbox #(mux_4to1_mon_pkt) mon2sb;
  mux_4to1_generator gen;
  mux_4to1_driver drv;
  mux_4to1_monitor mon;
  mux_4to1_scoreboard sb;
  function void build(int n);
    gen2drv = new();
    drv2sb = new();
    mon2sb = new();
    gen = new(gen2drv, n);
    drv = new(gen2drv, drv2sb);
    mon = new(mon2sb);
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
      $display("PASS: mux_4to1_tb mux class SV OK");
    else
      $display("FAIL: mux_4to1_tb - %0d error(s)", sb.errors);
  endfunction
endclass

class mux_4to1_test;
  mux_4to1_env env;
  function new();
    env = new();
  endfunction
  task run(int n = 32);
    env.build(n);
    env.run(n);
    env.report();
  endtask
endclass

module mux_4to1_tb;
  logic clk;
  mux_4to1_if vif();

  mux_4to1 dut (
    .sel(vif.sel),
    .d0(vif.d0),
    .d1(vif.d1),
    .d2(vif.d2),
    .d3(vif.d3),
    .y(vif.y)
  );

  always #5 clk = ~clk;

`ifndef VERILATOR
  covergroup cg_mux @(posedge clk);
    cp_sel: coverpoint vif.sel { bins s[] = {[0:3]}; }
    cp_y:   coverpoint vif.y;
    cx_sel_y: cross cp_sel, cp_y;
  endgroup
  cg_mux cg = new();
`endif

  initial begin
    mux_4to1_test t;
    $dumpfile("mux_4to1_tb.vcd");
    $dumpvars(0, mux_4to1_tb);
    void'($urandom(1));
    clk = 0;
    vif.sel = '0; vif.d0 = '0; vif.d1 = '0; vif.d2 = '0; vif.d3 = '0;
    t = new();
    t.run(32);
    $finish;
  end
endmodule
