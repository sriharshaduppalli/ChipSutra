# spec2rtl: contract-driven RTL generation

Last updated: 2026-12-21

**Goal:** ChipSutra turns a specification into synthesizable SystemVerilog RTL that compiles, synthesizes, matches the interface the spec states, and is checked against a testbench whose checker never saw the generated RTL.

**Principle:** spec2rtl is the third front door onto the engine described in [SPEC2TB_RTL2TB_ARCHITECTURE.md](./SPEC2TB_RTL2TB_ARCHITECTURE.md). It reads the same verification contract as spec2tb, and its output is checked by the spec2tb bench. Nothing about the generated RTL is trusted because a model wrote it; every claim is earned by a gate.

**Honest boundary:**

- Generated RTL is never called sign-off or tapeout RTL. The best label it can earn locally is "verified against a golden or reference", and even that is simulation evidence, not a proof.
- When one model writes both the RTL and the checker from the same spec, agreement does not prove correctness: both can misread the spec the same way. That case is labelled separately (section 5).
- Behaviour the spec does not state is not invented. It becomes an ambiguity question or a documented `// ASSUMPTION:` comment.
- Timing closure, power and area need synthesis and power tools; spec2rtl reports them as not verified.

---

## 1. Where the code stands (December 2026)

| Piece | Location | Status |
|---|---|---|
| Generation | `server.py:generate_stream` with `MODULE_PROMPTS["spec2rtl"]` and `generation_rules.SPEC2RTL_RULES` | One model call; output streamed as-is |
| Readiness gate | `spec_checklist.analyze_spec`, `spec_gate_blocks`, `exploratory_stub_rtl` | Scores clock, reset and I/O; behind `CHIPSUTRA_SPEC_GATE` it emits a documented stub |
| Post-checks | `fpga_lint.lint_fpga`, `_rule_findings`, auto-formal pack from `formal_props.build_auto_formal` | Keyword lint only; SVA saved beside the RTL |
| Contract | `dv/contract` (M1) | Built from the spec; not yet used by spec2rtl |

What is missing: the RTL is never compiled or synthesized, its ports are never compared with the spec, it is never simulated, there is no repair loop, and the output carries no claim label.

---

## 2. Pipeline

```mermaid
flowchart TB
  spec[Specification] --> contract[Spec contract<br/>dv/contract]
  contract --> amb{Blocking<br/>ambiguities?}
  amb -- yes --> ask[Ask the user /<br/>exploratory stub]
  amb -- no --> shell[Deterministic shell<br/>header, parameters, clock, reset style]
  shell --> gen[Model writes the internals<br/>or a parametric template fills them]
  gen --> gates[Gates, cheapest first]
  gates -- fail --> repair[Repair prompt with<br/>the failing evidence]
  repair --> gen
  gates -- pass --> bench[spec2tb bench<br/>checker never sees the RTL]
  bench --> label[RTL claim label<br/>+ evidence record]
```

1. **Contract.** `contract_from_spec` gives ports, widths, clock, reset name, polarity and style, timing parameters, requirements, verification items and ambiguities.
2. **Ambiguities.** Blocking ones (mixed reset style, contradictory timing) are asked before generation. Generate without answers produces at most an `exploratory` result.
3. **Shell.** The module header comes from the contract, not from the model: exact port names, directions and widths, the timing parameters, and the reset style stated in the spec. The model is told to copy it. If the model returns an ANSI header that differs, the contract header is restored deterministically and the run records it.
4. **Internals.** The model writes the logic. For families ChipSutra already has goldens for, a parametric template writes it instead (stage S2).
5. **Gates** (section 3), then a bounded **repair loop**: the failing evidence (compiler messages, contract findings, latch or driver warnings) goes back to the model. The best attempt is kept; a later attempt never replaces a better one.
6. **Verification** with the spec2tb bench (stage S3).
7. **Evidence.** RTL, bench, gate results, contract findings and provenance hashes go into the generation record.

---

## 3. Gates

Cheapest first. A gate that could not run is reported as "not run", never as passed.

| Gate | Engine | Fails when | Blocking |
|---|---|---|---|
| `parse` | `rtl_ports.extract_modules` | No module with ports | yes |
| `contract` | `dv/contract.merge_contracts` | Any port, width, direction, reset-style or bit-period mismatch, or spec port names that do not appear in the RTL | yes |
| `lint` | Verilator `--lint-only -Wall` | Any `%Error`; latch inferred; multiple drivers; an output port never driven | yes |
| `synth` | Yosys `proc; check; synth` | Synthesis error or inferred latch | yes (not run when Yosys is absent) |
| `rules` | `fpga_lint`, ChipSutra rules | `initial` in RTL, `real`, vendor primitives, `#` delays | no (warnings) |
| `simulate` | spec2tb bench in Verilator (S3) | Checker mismatch on the generated RTL | yes |
| `formal` | spec SVA, bounded (S3) | Counterexample | yes; bounded passes are never called proofs |

Width warnings and unused signals are reported but do not block; they are common in correct RTL.

---

## 4. Templates for known families (S2)

The golden families in `tb_dut_goldens.py` (counter, FIFO, UART TX, shifter, mux, parity, gray, edge detect, PWM, debounce, synchronizer, APB register bank, AXI-Lite slave) each get a parametric RTL template driven by the contract parameters. When the spec binds to a family:

- the RTL is written without a model call;
- the family golden verifies it, so the label can reach `verified`;
- the model is used only for what the template cannot express, and any model-written block is gated like the rest.

Templates are kept apart from the bench goldens they are checked against. A template and its checker sharing code would be the same self-agreement problem as section 5.

---

## 5. RTL claim labels

| Label | Earned when | Meaning |
|---|---|---|
| `exploratory` | The spec failed the readiness gate, or blocking ambiguities were not answered | A documented starting point, not a design |
| `failing` | A blocking gate still fails after the repair budget | Shown with the failing evidence; never hidden |
| `unchecked` | Verilator is unavailable, so lint could not run | Nothing was verified |
| `draft` | Parse, contract and lint pass (synthesis passes or is reported as not run) | Structurally sound and matches the stated interface; behaviour not yet checked |
| `spec_consistent` | `draft`, and the spec2tb bench passes with a checker from a separate, validated model run, and the checker kills a mutant of the RTL | Agrees with an independent reading of the spec |
| `self_consistent` | As above, but the checker came from the same model run or was not validated | Agreement only; flagged as possibly sharing a misreading |
| `verified` | `draft`, and a built-in golden or user reference RTL passes against it | Checked against an independent reference |

`spec_consistent` and `verified` need S3. S1 can earn at most `draft`.

---

## 6. Stages and dependencies

| Stage | Includes | Depends on | Done when |
|---|---|---|---|
| **S1** | Contract-driven shell and prompt block; header restore; parse, contract, lint and synthesis gates; bounded repair loop; RTL labels up to `draft`; label and gates in the UI | M1 | Generated RTL that does not compile or whose interface disagrees with the spec is labelled `failing` with the evidence; repair improves or keeps the best attempt |
| **S2** | Parametric templates for the golden families, kept separate from the goldens | M2 | Each family template passes its golden and kills mutants; no model call for a bound family |
| **S3** | spec2tb bench on generated RTL; separate validated checker run; mutation; bounded formal on spec SVA; `spec_consistent`, `self_consistent`, `verified` | M4 | A seeded spec misreading is caught by the independent checker and labelled correctly |
| **S4** | Evidence record for generated RTL; (spec, RTL) pairs that earned `spec_consistent` or better captured for training; evaluation suite with targets for pass rate and repair rounds | M6, M9 | Evaluation suite runs nightly with published targets |

S1 runs alongside M2. S2 lines up with M2 and M3, S3 follows M4, and S4 joins M9.

---

## 7. Non-goals

- Timing closure, floorplanning, power intent (UPF) and area optimisation.
- Analog or mixed-signal blocks.
- Multi-module SoC integration beyond a top that instantiates generated or uploaded blocks.
- Any claim of tapeout readiness.
