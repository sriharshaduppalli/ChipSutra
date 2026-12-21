# spec2tb and rtl2tb: unified testbench architecture

Last updated: 2026-12-21

**Goal:** ChipSutra builds a self-checking testbench from either input: a specification (**spec2tb**) or RTL (**rtl2tb**). The output is **Pure SystemVerilog** or **UVM**.

**Principle:** one verification engine, two front doors. The two flows differ in only two places:

1. How the *verification contract* is built.
2. Where the *oracle* (the expected-behaviour model) comes from.

Everything after that is shared: the protocol drivers and monitors, the bench assembly, simulation, mutation scoring, formal, coverage, spec traceability and sign-off evidence.

**Honest boundary:**

- Behaviour a spec does not state is not checked. It shows up as a coverage gap or an ambiguity question; the bench never guesses it.
- A bench whose model came from the RTL is never reported as independent.
- Simulation and bounded formal results are never called proofs.
- Power, area and clock-gating targets are reported as needing synthesis and power tools.

---

## 1. Where the code stands (December 2026)

| Gap | Location | Consequence |
|---|---|---|
| Two bench orchestrators | `server.py:generate_stream` and `signoff_autopilot.py:run_auto_verify_pipeline` | Generate has spec-only intake, RAG, UVM and `tb_spec_fill`, but no best-of-N or exhaustive run. Auto-Verify needs RTL, is Pure SV only, and has the strong evidence stages. |
| Spec unused when RTL is present | `generate_stream` extracts `spec_ir` only for spec-only input. Auto-Verify always uses `tb_model_fill`. | With both inputs, the checker is derived from the RTL, so a mismatch between RTL and spec cannot be caught. |
| Monolithic goldens | Each `render_<proto>_class_tb` in `tb_dut_goldens.py` | Pin driving, protocol decoding and the reference model are fused, so nothing is reusable for a new design. |
| Flat reference model | `scoreboard_fill = {predict_fn, check_fn}` | No state, no transactions, no ordering or latency policy. |
| Claim vocabulary drift | `admit_tb_source` emits `golden` / `unproven` / `refuse`; Auto-Verify adds `promoted`; spec-fill shows `golden` mid-stream and the final `public_claim` reverts it | Gating is safe, but a label means different things in different flows. |
| UI copy | `ProjectDetail.jsx` says every bench is LLM-written | `gen_mode="auto"` often routes to deterministic benches. |
| UVM is not simulated locally | `commercial_sim_pack.py` | UVM benches are exported for Questa, VCS or Xcelium; the evidence chain only runs Pure SV in Verilator. |

---

## 2. Target architecture

```mermaid
flowchart TB
    subgraph intake [Intake]
        S[Spec: text, PDF, register map] --> SC[Contract from spec]
        R[RTL] --> RC[Contract from RTL]
    end
    SC --> M[Merge and conflict findings]
    RC --> M
    M --> VC[(Verification contract)]
    VC --> IF[Interface library: drivers, monitors, protocol checkers]
    VC --> OR[Oracle selection]
    OR --> O1[Golden model]
    OR --> O2[Spec model, written blind]
    OR --> O3[Reference RTL]
    OR --> O4[Model from RTL: not independent]
    OR --> O5[X-check only]
    IF --> AS[Bench assembler]
    OR --> AS
    VC --> AS
    AS --> SV[Pure SV layered bench]
    AS --> UVM[UVM bench]
    SV --> EN[Shared engine: fast lane or full lane]
    UVM --> EN
    EN --> EV[Evidence: sim, mutation, formal, coverage, spec trace, claim]
    EV --> SO[Sign-off]
```

### 2.1 Verification contract

One typed description of the design, produced by both front doors. It is stored as dataclasses validated against a JSON schema, and every entry records its source span (the spec line or RTL location) and a confidence.

```yaml
version: "1.0"
design:   { name: uart_tx, kind: sequential_transaction }   # combinational | sequential_transaction | fsm | pipeline | bridge
clocks:   [{ name: clk, freq_hz: 50e6 }]
resets:   [{ name: rst_n, active: low, style: sync, effect: "tx_out=1, tx_busy=0" }]
interfaces:
  - { name: cmd,  protocol: strobe_when_idle, role: in,  signals: { data: tx_data, valid: tx_start, busy: tx_busy } }
  - { name: line, protocol: uart_line_8n1,    role: out, signals: { line: tx_out }, params: { clks_per_bit: 434 } }
transactions:
  - { name: byte_in,   interface: cmd,  fields: [{ name: data, width: 8 }] }
  - { name: frame_out, interface: line, fields: [{ name: data, width: 8 }] }
behaviour:
  - id: B1
    on: byte_in
    guard: "not busy"
    effect: "emit frame_out(data); busy for 10 bit periods"
    latency: { min: 1, max: 2, unit: cycles }
    ordering: in_order            # in_order | any_order | keyed
    src: "spec:L3"
checks:
  - { id: C1, kind: invariant, text: "line idles high when not busy", src: "spec:L9" }
coverage:
  - { id: CV1, target: byte_in.data, bins: ["8'h00", "8'hFF", "default"] }
  - { id: CV2, target: "byte_in while busy", kind: event }
verification_items:
  - { id: VER-4, text: "mid-frame tx_start rejection", test: start_while_busy_ignored, covers: [B1, CV2] }
non_functional:
  - { id: NF1, kind: power, value: "< 0.3 mW", verifiable_in_sim: false }
ambiguities:
  - { id: A1, question: "Is tx_start level or pulse?", default: pulse, blocking: false }
provenance: { spec_sha256: "...", rtl_sha256: "...", extractor: "spec_ir 0.2 + llm" }
```

- **Contract from spec:**
  - Starts from `spec_ir` and `spec_checklist`, which extract the facts rules can find reliably.
  - The LLM then fills the fields rules cannot extract (behaviour, transactions, latency, coverage bins). Its output is schema-constrained and cross-reference checked.
  - Anything unresolved goes to `ambiguities`.
- **Contract from RTL:** built from `rtl_ports`, `rtl_ir`, `design_analyze` and `dv_planner.classify_dut`. It records ports, parameters, clocks, resets, the detected protocol, FSM states and the CSR stance.
- **Merge:** when both inputs exist, ports, widths, reset style and timing are compared. Conflicts become sign-off findings. This generalises the reset-style and bit-period checks in `spec_trace.py`.

### 2.2 Interface library

Each protocol is an agent with a driver, a monitor and a protocol checker, and it renders as either Pure SV classes or a UVM agent (driver, monitor, sequencer). Protocol checkers are independent of the design's function. Even when no independent functional oracle exists, an rtl2tb bench still checks the protocol rules.

| Wave | Families |
|---|---|
| v1 | Plain wires (combinational), valid/ready stream, strobe with busy, APB, AXI-Lite, UART line |
| v2 | AHB, Wishbone, Avalon, SPI, I2C, CAN |
| User VIP only | AXI4, ACE, CHI, PCIe, CXL, UCIe, DDR, USB, MIPI: these stay on `tb_vip_stub`, because ChipSutra never invents their handshakes |

**Status (M2):** v1 is implemented in `backend/dv/interfaces`.

- `bind_interfaces(module)` maps ports to families. Each port is claimed at most once, and clock and reset are never claimed. Plain wires are used only when nothing else binds and no uncovered protocol (AHB, Wishbone, Avalon, SPI, I2C, CAN, or a user-VIP protocol) is detected. An uncovered protocol is reported, never treated as wires.
- The bindings are recorded in the contract as `interfaces` rows. They are checked by `Contract.validate()` and shown in the Spec Traceability panel. A UART line with no bit period in the RTL takes the period from the specification when the contracts merge. With no period at all, the framing rule is left out and a note says so.
- `render_sv_classes` and `render_uvm_agent` produce the agent. `render_checker` produces a protocol checker module with input ports only. `render_protocol_bench` builds a protocol-only bench in either methodology; its PASS text says there is no functional oracle. `attach_protocol_checkers` adds checkers to an existing bench.
- Every rule is proven to fire by a scripted Verilator harness that sends legal and illegal sequences (`tests/test_interfaces.py`). Rules that test for X or Z are marked four-state only, because Verilator is two-state and they cannot fire there.

**Timing convention:**

- Drivers change DUT inputs 1 ns after the rising edge. Class monitors sample on the falling edge.
- Checker modules sample on the rising edge, so they see exactly what the DUT sees. In Verilator, a write made in the same time step as the rising edge is already visible at that edge, so sampling on the falling edge would judge a different cycle than the DUT does.
- In protocol benches, DUT outputs reach the interface through a timed copy after the rising edge. Verilator 5.032 does not converge when a combinational DUT path connects two virtual-interface signals.

**Goldens:** `tb_dut_goldens.py` and `tb_uvm_skeleton.py` are unchanged in M2, and the render snapshot hashes pin them. So the eval-suite goldens and the mutation kill rate are unchanged by construction. With checkers attached, the AXI-Lite, UART line and plain-wire goldens are clean. Two goldens break protocol rules; M3 fixes both when it rebuilds the goldens on these agents:

- The APB golden holds PENABLE for two edges, so every access runs twice (rule A4), and its first transfer has no setup edge (A1). The double access also hides that the `apb_regs` eval DUT registers PRDATA on the completion edge.
- The AXI-Stream golden drives valid and data at random, whatever the state of ready (VR1, VR2).

### 2.3 Oracle layer

The flat `predict_fn` / `check_fn` pair becomes a transaction-level SystemVerilog model class. The same source text is used in both output methodologies.

```systemverilog
class {dut}_model;
  function void reset();
  function void on_input({dut}_in_txn t);
  function bit  has_expect();
  function {dut}_out_txn pop_expect();
endclass
```

The scoreboard compares the model's expected transactions with the transactions the monitors observe. The ordering policy and latency window come from the contract. In UVM, the model is wrapped in a predictor component that feeds a `uvm_scoreboard`.

| Oracle | Source | Independent? |
|---|---|---|
| Golden | Curated models refactored out of `tb_dut_goldens.py` / `tb_skeleton.py` | Yes |
| Spec model | LLM sees only the contract and spec text. Two or three versions are written, then validated on spec examples and invariants. This grows out of `tb_spec_fill`. | Only when validated |
| Reference RTL | User-supplied reference design, through `exhaustive_tb` and `equiv_check` | Yes |
| Model from RTL | `tb_model_fill` | No |
| X-check only | None | No |

### 2.4 Bench assembler

The assembler combines the contract, interface agents, oracle, coverage and tests into a bench. Each verification item becomes a named test that prints `TEST <name> PASS|FAIL`, so the spec trace works for every design family, not only UART.

| Output | Renderer (evolves from) |
|---|---|
| Pure SV layered bench | `_layered_shell` in `tb_dut_goldens.py` |
| UVM bench | `tb_uvm_skeleton.py` |
| cocotb (scaffold export only) | `cocotb_scaffold.py` |

OVM and VMM are removed from the UI. They stay in the backend as legacy.

**Status (M3a):** the oracle layer and the assembler are implemented in `backend/dv/oracle` and `backend/dv/bench`, with golden models for counters, synchronous FIFOs and UART transmitters. Production routing is unchanged: the legacy goldens still serve those families, and the render snapshots pin them.

- A `Model` holds the model class body, the compared fields, coverage points and named tests. `render_model` and `render_scoreboard` produce one text that both methodologies include unchanged. Wire bindings are compared every cycle (lockstep). Transaction bindings such as UART command to line are compared per transaction, and expectations left at the end of the test are failures.
- `select_oracle(module)` returns a golden model only when the design drives exactly the ports that model covers, and has a reset where the model needs one. Anything else returns None; it is never a near match.
- `assemble(module)` builds a `BenchPlan` from the interface bindings and the model. `render_bench(plan, "sv" | "uvm")` produces the bench. Each test prints `TEST <name> PASS|FAIL`, and each test carries tags, so `spec_trace` maps verification items for every family. Each coverage point prints how often it was hit. The PASS line names the model and its source and says simulation, not a proof. A bench that compared nothing, or whose monitors saw no traffic, fails.
- A reset during a UART frame cuts that frame short. The line monitor drops it, and the bench flushes the model's expectation, so the bench does not report a false failure.
- When the RTL, spec and settings give no UART bit period, the first test sends one calibration frame. The monitor measures the period from its start bit, and the framing rule stays off.

Mutation kills on the eval designs (every applicable operator, Verilator 5.032), pinned by `tests/test_bench_assembler.py` and run in the CI `golden-rtl` job:

| Design | Legacy golden | Assembled bench |
|---|---|---|
| `counter_en` | 5/5 | 5/5 |
| `sync_fifo8` | 6/7 | 7/7 (`fill_to_full` also kills `stuck_output`) |
| `uart_tx`, bit period given | 5/6 | 5/6 (the survivor changes a reset value that the start of a frame always overwrites, so it is equivalent) |
| `uart_tx`, bit period unknown | n/a | 4/6 |

With an unknown period, `eq_to_neq` survives because the mutant is a well-formed one-clock-per-bit transmitter, so calibration accepts it. The legacy golden kills that mutant only through a check that also fails a **correct** `uart_tx` at one clock per bit. A test pins this false alarm.

**Status (M3b):** Generate and Auto-Verify now use the assembler for these families. `dv.bench.route_bench(module, methodology)` returns the assembled bench only when the design already holds a golden claim and a golden model covers it exactly. In every other case, including an assembly error, the caller keeps its legacy path. `CHIPSUTRA_ASSEMBLED_BENCH=0` turns the route off.

- **Generate:** Pure SV and UVM requests use the assembled bench as the deterministic bench (engine `assembled`). The LLM is still skipped for these designs unless `gen_mode=llm`. The assembled bench is also the fallback when the LLM path fails.
- **Auto-Verify:** stage 2 starts from the assembled bench (engine `assembled`, checker source `golden_class`).
  - The closed loop receives it as the skeleton too. If the bench builds and then fails, that is evidence against the design, so the bench is neither edited nor swapped for another bench.
  - Coverage closure measures the bench once. Its named tests set the stimulus, so there is no longer-run re-render.
  - Multi-seed regression reseeds it.
  - The spec trace maps verification items through the tests' own tags, so a counter or FIFO spec traces as a UART spec does.
- **Lint:** the assembled Pure SV bench now has a generator class and a waveform dump. Three lint false positives were fixed:
  - a `return;` in a task, which is legal;
  - a declaration with an initializer;
  - a model reset with the DUT whose scoreboard compares every field, which does check the post-reset state.

  The assembled bench now meets the same class-lint bar as the legacy goldens.

M3c remains: add the model-from-RTL and reference-RTL oracles; rebuild the APB and stream goldens on the interface agents.

### 2.5 One engine, two lanes

Generate and Auto-Verify call the same staged pipeline, extracted from `run_auto_verify_pipeline`.

- **Fast lane (Generate):** assemble, compile, quick simulation.
- **Full lane (Auto-Verify):** adds best-of-N, exhaustive, equivalence, formal, assertion mutation scoring, coverage closure, multi-seed regression, spec trace and debug-agent triage.

**UVM evidence twin.** Verilator does not run UVM here. For a UVM request the assembler also renders the Pure SV twin from the same contract, model class and test list, and the evidence chain runs on that twin. The UVM bench ships with the vendor pack. Its claim states that the evidence comes from the Pure SV twin, with matching model and test-list hashes; it never reports a local UVM pass. If a commercial simulator is configured, the UVM bench runs there as well.

---

## 3. The two front doors

### spec2tb (spec in, RTL optional)

1. Build the contract from the spec. Blocking ambiguities are asked in the UI; non-blocking ones are recorded as assumptions.
2. Bind each interface to an agent in the library.
3. Write the spec model blind, in two or three versions:
   - validate the versions in a model-only Verilator harness against the spec's examples and invariants;
   - turn disagreements between versions into ambiguity questions.
4. Assemble the bench.
   - **No RTL yet:** compile against `bench_claim.dut_stub_sv`.
   - **RTL arrives (spec2rtl output or an upload):** merge the contracts, bind ports, and run either lane. spec2rtl itself is described in [SPEC2RTL_ARCHITECTURE.md](./SPEC2RTL_ARCHITECTURE.md).
5. Triage mismatches as an RTL bug, a model bug or a spec ambiguity, using `debug_agent.py`. The model is never edited to match the RTL without a spec citation, the same rule as the golden hold in `closed_loop.py`.

### rtl2tb (RTL in)

1. Build the contract from the RTL and detect the protocol, so every bench gets correct drivers, monitors, protocol checkers and coverage.
2. Pick the oracle in priority order:
   1. A golden-family match.
   2. User reference RTL.
   3. **Recovered intent:** `rtl2spec` drafts a spec, the user confirms or edits it, and it becomes a spec contract with a blind model. The label is `confirmed_intent`. It counts as independent only after human confirmation, because the draft came from the RTL.
   4. Otherwise, the model from RTL, labelled not independent.
3. Formal apps (X-propagation, reset, deadlock, connectivity), the SVA from `formal_props` and the protocol checkers remain independent evidence in every case.

---

## 4. Trust labels

| `checker_source` | Meaning | Counts as independent for sign-off? |
|---|---|---|
| `golden_class` | Curated model | Yes |
| `reference_rtl` | User reference design | Yes |
| `spec_model_validated` | Model versions agree, spec examples pass, mutation kill score meets the threshold | Yes |
| `confirmed_intent` | Spec model built from a recovered spec that a human confirmed | Yes, with the confirmation recorded |
| `spec_model_unvalidated` | Spec model that has not met the validation bar | No |
| `model_from_rtl` | Model written by looking at the RTL | No |
| `x_check_only` | Outputs are only checked for X | No |

Claim `label` values are one vocabulary across both flows: `golden`, `promoted`, `proven`, `unproven`, `refuse`. They are owned by `bench_claim.py` and gated in `signoff_evidence.py`.

---

## 5. Package layout

New code lives in `backend/dv/`. It wraps existing modules through adapters, and families migrate one at a time. Render snapshots and eval-suite parity checks gate every step.

```
backend/dv/
  contract/   schema.py  from_spec.py  from_rtl.py  merge.py  ambiguity.py
  interfaces/ base.py  registry.py  wires.py  valid_ready.py  strobe_busy.py  apb.py  axi_lite.py  uart_line.py
  oracle/     base.py  golden.py  spec_model.py  rtl_model.py  reference_rtl.py  validate.py  select.py
  bench/      assemble.py  render_sv.py  render_uvm.py  tests.py  coverage.py
  engine/     pipeline.py  lanes.py  triage.py
  evidence/   claim.py  trace.py
```

---

## 6. Roadmap (merged with the earlier queue)

The earlier items p3 to p7 are folded in where they coincide with this work:

- **p3:** simulator-judged preference pairs from best-of-N.
- **p4:** spec-grounded coverage and formally proven waivers.
- **p5:** optimised stimulus and regression intelligence.
- **p6:** formal apps and k-induction lemma strengthening.
- **p7:** verifiable sign-off certificate.

| Earlier item | Coincides with | Additional work |
|---|---|---|
| p3 | Spec-model versions (M4) and best-of-N in both lanes (M6) produce simulator-judged pairs | Pair export, exemplar distillation, VLSI-LLM sync (M9) |
| p4 | Contract coverage bins plus generic spec trace (M3) | Waivers for coverage proven unreachable, which need p6 (M8). Only an unbounded proof or a human signature can waive a bin. |
| p5 | Existing coverage-closure and multi-seed regression stages | Optimised stimulus aimed at contract coverage; bucketing, flaky detection, bisect (M7) |
| p6 | Formal apps as independent rtl2tb evidence (M5) | LLM lemma strengthening for k-induction (M8) |
| p7 | Contract provenance, unified claims, uniform evidence (M1, M6) | Repro manifest and third-party verify command (M10) |

| # | Milestone | Includes | Done when |
|---|---|---|---|
| M1 | Contract foundation | Contract schema; built from spec and from RTL; merge with conflict findings; one claim vocabulary; provenance hashes; spec used when RTL is also given; Auto-Verify uses the spec checker when a spec exists; methodology limited to Pure SV and UVM | Render snapshots unchanged; conflict findings tested |
| M2 | Interface library v1 | v1 families extracted from goldens, rendered as Pure SV classes and as UVM agents | Eval-suite designs pass with their goldens; mutation kill rate not lower; UVM output passes `tb_uvm_lint` |
| M3 | Oracle layer, assembler, spec traceability | Model class; golden, model-from-RTL and reference-RTL oracles; both renderers; named tests and coverage from verification items; generic spec trace | UART, FIFO and counter rebuilt with equal kill scores; spec trace beyond UART |
| M4 | **spec2tb** | Blind spec model, two or three versions; model-only validation harness; ambiguity UI; triage; preference-pair capture | Specs written for the eval designs, with targets for validated-model rate, bugs found and false alarms |
| M5 | **rtl2tb** | Golden, reference RTL or confirmed intent; protocol checkers; formal apps | Protocol-correct bench for every supported interface; honest independence label |
| M6 | One engine, both outputs | Shared pipeline (fast and full lanes); UVM with Pure SV evidence twin and vendor pack; UI copy fixed | Same input gives the same evidence in both flows |
| M7 | Stimulus and regression intelligence | Optimised stimulus aimed at contract coverage; bucketing, flaky detection, bisect | Faster coverage closure than the current closure stage on the eval set |
| M8 | Formal strengthening and waivers | Lemma strengthening; waivers for formally unreachable coverage | More properties closed by induction; every waiver backed by an unbounded proof or a signature |
| M9 | Evaluation, promotion, learning | Seeded-bug evaluation nightly; validated models promoted into the golden library; preference export and distillation | Metrics dashboard; VLSI-LLM export `--check` in sync |
| M10 | Sign-off certificate | Manifest of contract, model, bench and tool hashes, seeds and evidence; verify command | A third party reproduces the verdict from the bundle |

**Dependencies:**

- M1 → M2 → M3.
- M4 and M5 each need M3.
- M6 needs M4 and M5.
- M7 needs M6.
- M8 needs M5.
- M9 needs M4 and M6.
- M10 comes last.

---

## 7. Decisions

- **Reference model language:** SystemVerilog classes. Mutation scoring, best-of-N, multi-seed regression, the closed loop, exhaustive runs and assertion scoring all assume a Verilator SystemVerilog bench.
- **Output methodologies:** Pure SV and UVM. Other verification languages can be added later as extra renderers in the assembler.
- **Migration:** strangler pattern. Existing generators keep working until their family moves to the new layers; snapshots must stay unchanged or every change must be explained.

## 8. Risks

- **Weak spec models from small local models.** Mitigated by agreement between model versions, validation on spec examples, escalation through `llm_router`, and an honest fallback to a not-independent label.
- **Simulation cost of multiple model versions.** Kept to the full lane; the fast lane uses one version.
- **Refactor regressions.** Mitigated by render snapshots, eval-suite parity and mutation-score parity on every PR.

See also [ADVANCED_DV_ARCHITECTURE.md](./ADVANCED_DV_ARCHITECTURE.md) and [SIGNOFF_EVIDENCE.md](./SIGNOFF_EVIDENCE.md).
