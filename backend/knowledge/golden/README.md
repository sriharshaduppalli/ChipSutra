# Golden reference DUTs

Hand-written, known-good RTL and testbenches. They serve four purposes:

- **Regression fixtures.** If lint, simulation, VCD capture, coverage or synthesis
  regresses, these files fail first and the cause is the tool wiring, not a model
  hallucination. `tests/test_reference_tbs.py` simulates every `*_tb.sv` here against
  the DUT it instantiates.
- **Prompt style references.** `rag.py` only chunks `knowledge/*.txt`, but
  `generation_rules.GOLDEN_REF_BY_PROTOCOL` injects `axi_lite_class_sv_tb.sv` (AXI-Lite)
  and `apb_class_sv_tb.sv` (APB) into bus-protocol TB prompts.
- **Fine-tuning targets.** `scripts/export_lora_dataset.py` exports each testbench
  as a clean target, paired with the DUT it instantiates.
- **Importable examples.** `POST /api/projects/{id}/import-golden` copies them into a
  project; the descriptions below are what the UI shows.

Some testbenches target eval-suite DUTs (`scripts/eval_suite/duts/`): `counter_class_sv_tb.sv`
needs `counter_en.sv`, `apb_class_sv_tb.sv` / `apb_smoke_sv_tb.sv` need `apb_regs.sv`, and
`parity_class_sv_tb.sv` needs `sample_parity.sv`.

| File | What it is |
|------|------------|
| `counter.sv` | 8-bit counter — smallest possible lint/sim smoke test |
| `fifo.sv` | Parameterized synchronous FIFO (`WIDTH`, `DEPTH`) with `full`/`empty`/`count`, wrap-around pointers, overflow/underflow protection |
| `fifo_tb.sv` | Self-checking TB: reset state, underflow, fill-to-full, overflow, FIFO-order drain, pointer wrap, interleaved access |
| `sync_fifo_class_sv_tb.sv` | Layered Pure SV TB for `fifo.sv`: interface, generator, driver, monitor, queue scoreboard, env, test + covergroup |
| `axi_lite_slave.sv` | AXI4-Lite slave, four 32-bit registers in a 16-byte aperture, registered AW/W/B/AR/R handshakes, byte strobes, `OKAY` responses |
| `axi_lite_slave_tb.sv` | Self-checking TB: reset values, write-then-read every register, register independence, byte-enable write, `BRESP`/`RRESP` == `OKAY` |
| `axi_lite_smoke_sv_tb.sv` | Compact Pure SV AXI-Lite 4-register smoke with a `model_reg` scoreboard |
| `axi_lite_class_sv_tb.sv` | Layered Pure SV AXI4-Lite TB (IF/gen/drv/mon/sb/env/test + covergroup); AXI-Lite prompt style reference |
| `apb_smoke_sv_tb.sv` | Procedural APB SETUP/ACCESS smoke with a `model_reg` scoreboard (DUT: `apb_regs.sv`) |
| `apb_class_sv_tb.sv` | Layered Pure SV APB TB (IF/gen/drv/mon/sb/env/test + covergroup, DUT: `apb_regs.sv`); APB prompt style reference |
| `counter_class_sv_tb.sv` | Layered Pure SV TB (IF/gen/drv/mon/sb/env/test + covergroup) for `counter_en.sv` |
| `mux_4to1.sv` | 4:1 single-bit multiplexer |
| `mux_4to1_class_sv_tb.sv` | Combinational-safe layered Pure SV TB for `mux_4to1.sv` (no clocked VIF sampling) |
| `parity_class_sv_tb.sv` | Layered Pure SV TB (IF/gen/drv/mon/sb/env/test + covergroup) for `sample_parity.sv` |

`fifo_tb.sv` and `axi_lite_slave_tb.sv` call `$dumpfile("dump.vcd")` / `$dumpvars` so ChipSutra's
waveform path is exercised, print exactly `TEST PASSED` or `TEST FAILED (<n> errors)`, end
with `$finish`, and carry a watchdog so a stalled handshake cannot hang a run. The other
testbenches print `PASS:` / `FAIL:` lines; ChipSutra's simulation verdict accepts both forms.

## Running them in ChipSutra

1. Create (or open) a project and upload the DUT **and** its testbench, e.g.
   `fifo.sv` + `fifo_tb.sv`.
2. Open the **Simulate** panel, set the top module to the testbench (`fifo_tb` /
   `axi_lite_slave_tb`), choose mode **run**, and start.
3. The log should end with `TEST PASSED` and a VCD should appear in the waveform
   viewer. Mode **lint** on the DUT alone should report zero warnings.

## Running them from the CLI

```bash
cd backend/knowledge/golden

# Lint the synthesizable DUTs (what CI checks)
verilator --lint-only -Wall fifo.sv
verilator --lint-only -Wall axi_lite_slave.sv

# Simulate the self-checking testbenches
verilator --binary --timing --trace --top-module fifo_tb fifo.sv fifo_tb.sv
./obj_dir/Vfifo_tb

verilator --binary --timing --trace --top-module axi_lite_slave_tb \
          axi_lite_slave.sv axi_lite_slave_tb.sv
./obj_dir/Vaxi_lite_slave_tb
```

Icarus Verilog works too (`iverilog -g2012 -o sim fifo.sv fifo_tb.sv && vvp sim`),
though Verilator is the engine ChipSutra actually invokes.

## Honest scope

These are **block-level** examples, deliberately small enough to lint and simulate in
seconds. They are not silicon-proven IP:

- Single clock domain only — no CDC, no async FIFO, no reset-domain crossing.
- The FIFO is first-word-fall-through with combinational `rd_data`; a real design may
  want a registered output or almost-full/almost-empty flags.
- The AXI4-Lite slave supports one outstanding transaction, always answers `OKAY`
  (no `SLVERR` decode error), ignores `AxPROT`, and is not protocol-checked against a
  VIP — pass here means "handshakes and register semantics behave", not "AXI
  compliant".
- No formal properties, no coverage closure, no timing constraints.

Treat them as regression anchors and style references, not as drop-in IP.
