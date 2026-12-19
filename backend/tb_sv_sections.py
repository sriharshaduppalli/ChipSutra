"""Shared Pure SV layered-TB class sections (generator, test).

Every renderer that emits these classes calls the builders here so a fix to
one section lands in all goldens. Output text is pinned by
tests/test_render_snapshots.py.
"""
from __future__ import annotations


def generator_class(gen_cls: str, txn_cls: str) -> str:
    """Generator: `n_txns` randomized transactions into gen2drv; fatal on randomize failure."""
    return f"""class {gen_cls};
  mailbox #({txn_cls}) gen2drv;
  int n_txns;
  function new(mailbox #({txn_cls}) mb, int n);
    gen2drv = mb;
    n_txns = n;
  endfunction
  task run();
    {txn_cls} t;
    repeat (n_txns) begin
      t = new();
      assert(t.randomize()) else $fatal(1, "generator randomize failed");
      gen2drv.put(t);
    end
  endtask
endclass"""


def compact_generator_class(name: str) -> str:
    """Generator used by the directed protocol goldens (`{name}_generator` / `{name}_txn`)."""
    return f"""class {name}_generator;
  mailbox #({name}_txn) gen2drv;
  int n_txns;
  function new(mailbox #({name}_txn) mb, int n); gen2drv = mb; n_txns = n; endfunction
  task run();
    {name}_txn t; repeat (n_txns) begin t = new(); assert(t.randomize()); gen2drv.put(t); end
  endtask
endclass"""


def env_test_class(test_cls: str, env_cls: str, cycles: int) -> str:
    """Test for env classes without a virtual interface: build, run, report."""
    return f"""class {test_cls};
  {env_cls} env;
  function new();
    env = new();
  endfunction
  task run(int n = {cycles});
    env.build(n);
    env.run(n);
    env.report();
  endtask
endclass"""
