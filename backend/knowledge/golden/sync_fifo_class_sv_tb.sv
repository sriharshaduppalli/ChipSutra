// Gold reference: layered Pure SV for sync FIFO (IF/gen/drv/mon/sb/env/test)
// ChipSutra eval gold — NOT LLM output; queue scoreboard + covergroup
`timescale 1ns / 1ps

interface sync_fifo_if(input logic clk);
  logic       rst_n;
  logic       wr_en;
  logic [7:0] wr_data;
  logic       rd_en;
  logic [7:0] rd_data;
  logic       full;
  logic       empty;
  logic [3:0] count;
endinterface

class sync_fifo_txn;
  rand bit wr_en;
  rand bit rd_en;
  rand logic [7:0] wr_data;
  constraint legal_c {
    !(wr_en && rd_en);
  }
endclass

class sync_fifo_mon_pkt;
  logic [7:0] rd_data;
  logic       full;
  logic       empty;
  logic [3:0] count;
endclass

class sync_fifo_generator;
  mailbox #(sync_fifo_txn) gen2drv;
  int n_txns;
  function new(mailbox #(sync_fifo_txn) mb, int n);
    gen2drv = mb;
    n_txns = n;
  endfunction
  task run();
    sync_fifo_txn t;
    repeat (n_txns) begin
      t = new();
      assert(t.randomize()) else $fatal(1, "fifo randomize failed");
      gen2drv.put(t);
    end
  endtask
endclass

class sync_fifo_driver;
  virtual sync_fifo_if vif;
  mailbox #(sync_fifo_txn) gen2drv;
  mailbox #(sync_fifo_txn) drv2sb;
  function new(virtual sync_fifo_if vif,
               mailbox #(sync_fifo_txn) gen2drv,
               mailbox #(sync_fifo_txn) drv2sb);
    this.vif = vif;
    this.gen2drv = gen2drv;
    this.drv2sb = drv2sb;
  endfunction
  task reset();
    vif.rst_n = 1'b0;
    vif.wr_en = 1'b0;
    vif.rd_en = 1'b0;
    vif.wr_data = '0;
    repeat (4) @(posedge vif.clk);
    vif.rst_n = 1'b1;
    @(posedge vif.clk);
    #1;
  endtask
  task run(int n);
    sync_fifo_txn t;
    repeat (n) begin
      gen2drv.get(t);
      @(negedge vif.clk);
      if (vif.full)  t.wr_en = 1'b0;
      if (vif.empty) t.rd_en = 1'b0;
      vif.wr_en   = t.wr_en;
      vif.rd_en   = t.rd_en;
      vif.wr_data = t.wr_data;
      drv2sb.put(t);
    end
    @(negedge vif.clk);
    vif.wr_en = 1'b0;
    vif.rd_en = 1'b0;
  endtask
endclass

class sync_fifo_monitor;
  virtual sync_fifo_if vif;
  mailbox #(sync_fifo_mon_pkt) mon2sb;
  function new(virtual sync_fifo_if vif, mailbox #(sync_fifo_mon_pkt) mb);
    this.vif = vif;
    mon2sb = mb;
  endfunction
  task run(int n);
    sync_fifo_mon_pkt p;
    repeat (n) begin
      @(posedge vif.clk);
      #1;
      p = new();
      p.rd_data = vif.rd_data;
      p.full    = vif.full;
      p.empty   = vif.empty;
      p.count   = vif.count;
      mon2sb.put(p);
    end
  endtask
endclass

class sync_fifo_scoreboard;
  mailbox #(sync_fifo_txn) drv2sb;
  mailbox #(sync_fifo_mon_pkt) mon2sb;
  logic [7:0] q[$];
  localparam int DEPTH = 8;
  int errors;
  function new();
    q.delete();
    errors = 0;
  endfunction
  function void connect(mailbox #(sync_fifo_txn) d2s, mailbox #(sync_fifo_mon_pkt) m2s);
    drv2sb = d2s;
    mon2sb = m2s;
  endfunction
  function void predict(bit wr, bit rd, logic [7:0] wdata);
    bit do_read  = rd && (q.size() > 0);
    bit do_write = wr && (q.size() < DEPTH);
    if (do_read)  void'(q.pop_front());
    if (do_write) q.push_back(wdata);
  endfunction
  function bit check(logic [7:0] rd_data, bit full, bit empty, logic [3:0] count);
    bit ok = 1'b1;
    if (empty !== (q.size() == 0)) ok = 1'b0;
    if (full  !== (q.size() >= DEPTH)) ok = 1'b0;
    if (count !== 4'(q.size())) ok = 1'b0;
    if (q.size() > 0 && rd_data !== q[0]) ok = 1'b0;
    return ok;
  endfunction
  task run(int n);
    sync_fifo_txn t;
    sync_fifo_mon_pkt p;
    repeat (n) begin
      drv2sb.get(t);
      mon2sb.get(p);
      predict(t.wr_en, t.rd_en, t.wr_data);
      if (!check(p.rd_data, p.full, p.empty, p.count)) begin
        $error("[%0t] fifo mismatch count=%0d exp=%0d", $time, p.count, q.size());
        errors++;
      end
    end
  endtask
endclass

class sync_fifo_env;
  virtual sync_fifo_if vif;
  mailbox #(sync_fifo_txn) gen2drv;
  mailbox #(sync_fifo_txn) drv2sb;
  mailbox #(sync_fifo_mon_pkt) mon2sb;
  sync_fifo_generator gen;
  sync_fifo_driver drv;
  sync_fifo_monitor mon;
  sync_fifo_scoreboard sb;
  function new(virtual sync_fifo_if vif);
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
      $display("PASS: sync_fifo_tb class-based Pure SV OK");
    else
      $display("FAIL: sync_fifo_tb - %0d error(s)", sb.errors);
  endfunction
endclass

class sync_fifo_test;
  virtual sync_fifo_if vif;
  sync_fifo_env env;
  function new(virtual sync_fifo_if vif);
    this.vif = vif;
    env = new(vif);
  endfunction
  task run(int n = 40);
    env.build(n);
    env.drv.reset();
    if (vif.empty !== 1'b1 || vif.full !== 1'b0 || vif.count !== '0) begin
      $error("post-reset fifo flags invalid");
      env.sb.errors++;
    end
    env.run(n);
    env.report();
  endtask
endclass

module sync_fifo_tb;
  logic clk;
  sync_fifo_if vif(clk);

  fifo #(.WIDTH(8), .DEPTH(8)) dut (
    .clk(clk), .rst_n(vif.rst_n),
    .wr_en(vif.wr_en), .wr_data(vif.wr_data),
    .rd_en(vif.rd_en), .rd_data(vif.rd_data),
    .full(vif.full), .empty(vif.empty), .count(vif.count)
  );

  always #5 clk = ~clk;

`ifndef VERILATOR
  covergroup cg_fifo @(posedge clk iff vif.rst_n);
    cp_wr: coverpoint vif.wr_en;
    cp_rd: coverpoint vif.rd_en;
    cp_empty: coverpoint vif.empty;
    cp_full: coverpoint vif.full;
  endgroup
  cg_fifo cg = new();
`endif

  initial begin
    sync_fifo_test t;
    $dumpfile("sync_fifo_tb.vcd");
    $dumpvars(0, sync_fifo_tb);
    void'($urandom(1));
    clk = 0;
    t = new(vif);
    t.run(40);
    $finish;
  end
endmodule
