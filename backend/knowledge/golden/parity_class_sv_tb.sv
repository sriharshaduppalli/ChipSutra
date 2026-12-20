// Gold reference: layered Pure SV for sample_parity (IF/gen/drv/mon/sb/env/test)
// ChipSutra eval gold — NOT LLM output; race-free + covergroup
`timescale 1ns / 1ps

interface sample_parity_if(input logic clk);
  logic       rst_n;
  logic       valid;
  logic [7:0] data;
  logic       parity;
  logic       valid_out;
endinterface

class sample_parity_txn;
  rand bit valid;
  rand logic [7:0] data;
  constraint legal_c { valid inside {[0:1]}; }
endclass

class sample_parity_mon_pkt;
  logic parity;
  logic valid_out;
endclass

class sample_parity_generator;
  mailbox #(sample_parity_txn) gen2drv;
  int n_txns;
  function new(mailbox #(sample_parity_txn) mb, int n);
    gen2drv = mb;
    n_txns = n;
  endfunction
  task run();
    sample_parity_txn t;
    repeat (n_txns) begin
      t = new();
      assert(t.randomize()) else $fatal(1, "parity randomize failed");
      gen2drv.put(t);
    end
  endtask
endclass

class sample_parity_driver;
  virtual sample_parity_if vif;
  mailbox #(sample_parity_txn) gen2drv;
  mailbox #(sample_parity_txn) drv2sb;
  function new(virtual sample_parity_if vif,
               mailbox #(sample_parity_txn) gen2drv,
               mailbox #(sample_parity_txn) drv2sb);
    this.vif = vif;
    this.gen2drv = gen2drv;
    this.drv2sb = drv2sb;
  endfunction
  task reset();
    vif.rst_n = 1'b0;
    vif.valid = 1'b0;
    vif.data = '0;
    repeat (4) @(posedge vif.clk);
    vif.rst_n = 1'b1;
    @(posedge vif.clk);
    #1;
  endtask
  task run(int n);
    sample_parity_txn t;
    repeat (n) begin
      gen2drv.get(t);
      @(negedge vif.clk);
      vif.valid = t.valid;
      vif.data  = t.data;
      drv2sb.put(t);
    end
    @(negedge vif.clk);
    vif.valid = 1'b0;
  endtask
endclass

class sample_parity_monitor;
  virtual sample_parity_if vif;
  mailbox #(sample_parity_mon_pkt) mon2sb;
  function new(virtual sample_parity_if vif, mailbox #(sample_parity_mon_pkt) mb);
    this.vif = vif;
    mon2sb = mb;
  endfunction
  task run(int n);
    sample_parity_mon_pkt p;
    repeat (n) begin
      @(posedge vif.clk);
      #1;
      p = new();
      p.parity    = vif.parity;
      p.valid_out = vif.valid_out;
      mon2sb.put(p);
    end
  endtask
endclass

class sample_parity_scoreboard;
  mailbox #(sample_parity_txn) drv2sb;
  mailbox #(sample_parity_mon_pkt) mon2sb;
  logic expected_parity;
  bit   expected_valid;
  int   errors;
  function new();
    expected_parity = 1'b0;
    expected_valid  = 1'b0;
    errors          = 0;
  endfunction
  function void connect(mailbox #(sample_parity_txn) d2s, mailbox #(sample_parity_mon_pkt) m2s);
    drv2sb = d2s;
    mon2sb = m2s;
  endfunction
  function void predict(bit v, logic [7:0] d);
    expected_valid = v;
    if (v) expected_parity = ^d;
  endfunction
  function bit check(logic parity, logic valid_out);
    return (valid_out === expected_valid) &&
           (!expected_valid || (parity === expected_parity));
  endfunction
  task run(int n);
    sample_parity_txn t;
    sample_parity_mon_pkt p;
    repeat (n) begin
      drv2sb.get(t);
      mon2sb.get(p);
      predict(t.valid, t.data);
      if (!check(p.parity, p.valid_out)) begin
        $error("[%0t] parity mismatch got=%b exp=%b valid_out=%b",
               $time, p.parity, expected_parity, p.valid_out);
        errors++;
      end
    end
  endtask
endclass

class sample_parity_env;
  virtual sample_parity_if vif;
  mailbox #(sample_parity_txn) gen2drv;
  mailbox #(sample_parity_txn) drv2sb;
  mailbox #(sample_parity_mon_pkt) mon2sb;
  sample_parity_generator gen;
  sample_parity_driver drv;
  sample_parity_monitor mon;
  sample_parity_scoreboard sb;
  function new(virtual sample_parity_if vif);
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
      $display("PASS: sample_parity_tb class-based Pure SV OK");
    else
      $display("FAIL: sample_parity_tb - %0d error(s)", sb.errors);
  endfunction
endclass

class sample_parity_test;
  virtual sample_parity_if vif;
  sample_parity_env env;
  function new(virtual sample_parity_if vif);
    this.vif = vif;
    env = new(vif);
  endfunction
  task run(int n = 32);
    env.build(n);
    env.drv.reset();
    if (vif.parity !== 1'b0 || vif.valid_out !== 1'b0) begin
      $error("post-reset parity/valid_out not 0");
      env.sb.errors++;
    end
    env.run(n);
    env.report();
  endtask
endclass

module sample_parity_tb;
  logic clk;
  sample_parity_if vif(clk);

  sample_parity dut (
    .clk(clk),
    .rst_n(vif.rst_n),
    .valid(vif.valid),
    .data(vif.data),
    .parity(vif.parity),
    .valid_out(vif.valid_out)
  );

  always #5 clk = ~clk;

`ifndef VERILATOR
  covergroup cg_parity @(posedge clk iff vif.rst_n);
    cp_valid: coverpoint vif.valid;
    cp_par:   coverpoint vif.parity iff (vif.valid_out);
  endgroup
  cg_parity cg = new();
`endif

  initial begin
    sample_parity_test t;
    $dumpfile("sample_parity_tb.vcd");
    $dumpvars(0, sample_parity_tb);
    void'($urandom(1));
    clk = 1'b0;
    t = new(vif);
    t.run(32);
    $finish;
  end
endmodule
