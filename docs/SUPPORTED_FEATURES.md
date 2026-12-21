# Supported vs experimental features

Use this matrix to set expectations for **Community Edition** users and contributors.

**Legend:** ✅ Supported · 🧪 Experimental · 📋 Planned · ❌ Out of scope (Community)

## AI generation modules

| Module | Status | Notes |
|--------|--------|-------|
| Pure SV testbench (closed loop) | ✅ | Layered class TB; Verilator compile → sim → one mutant. Every result carries a **claim label** (below) |
| UVM testbench | ✅ | LLM output for a vendor simulator; **not run on Verilator**; human review required. OVM/VMM requests are still accepted by the API and served as the Pure SV equivalent, but are no longer offered in the UI |
| Verification contract | 🧪 | One description of the DUT built from the spec and/or the RTL (ports, clock, reset, timing, requirements, verification items, ambiguities). When both are given, spec/RTL disagreements on ports, reset style and bit period become findings; under the `signoff` profile a mismatch blocks |
| Interface library | 🧪 | Drivers, monitors and protocol checkers for plain wires, valid/ready stream, strobe with busy, APB, AXI-Lite and UART line, rendered as Pure SV classes or UVM agents. The contract lists the interfaces found. Protocol benches check protocol rules only; they have no functional oracle. The assembled benches for counters, FIFOs and UART transmitters are built on these agents ([design](./SPEC2TB_RTL2TB_ARCHITECTURE.md)) |
| Oracle layer and bench assembler | 🧪 | Golden model classes for counters, synchronous FIFOs and UART transmitters, assembled with the interface agents into Pure SV or UVM benches with named tests and coverage points. On the eval designs they kill at least the mutants the legacy goldens kill. Generate and Auto-Verify use these benches for designs a golden model covers exactly, and Auto-Verify traces spec verification items to their named tests. `CHIPSUTRA_ASSEMBLED_BENCH=0` restores the legacy goldens. Simulation evidence, not a proof ([design](./SPEC2TB_RTL2TB_ARCHITECTURE.md)) |
| SVA assertions | ✅ | |
| Checkers / reference models | ✅ | |
| Covergroups | ✅ | |
| Spec → RTL | 🧪 | Header (ports, widths, parameters) comes from the spec contract. Each result is checked against the spec's interface, Verilator `-Wall` lint (errors, latches, multiple drivers, undriven outputs) and Yosys synthesis when installed, with up to `CHIPSUTRA_SPEC2RTL_REPAIRS` (default 2) repair rounds. The result is labelled `exploratory`, `failing`, `unchecked` or `draft`; behaviour is not checked yet ([design](./SPEC2RTL_ARCHITECTURE.md)). Not sign-off RTL |
| RTL → spec | ✅ | Markdown spec |
| Testplan / coverage plan | ✅ | Markdown |
| Coverage-hole tests | 🧪 | Best with coverage text + RTL context |
| Debug analysis | ✅ | Log/report → ranked hypotheses |
| Formal hints | ✅ | LLM properties; not a proof engine |

### What a generated testbench claims

Every testbench Generate returns a `claim` (also shown as a badge in the UI and stored on the generation):

| Label | Meaning | What a sim PASS means |
|-------|---------|-----------------------|
| **golden** | The DUT's ports matched a built-in reference model (counter, FIFO, mux, parity, gray, edge, PWM, debounce, sync FF, ALU, shifter, AXI-Lite, APB, AXI-Stream, UART/SPI/I²C basics) and the bench scores against it | A functional check; one injected mutant must fail |
| **unproven** | A bench is emitted (random stimulus, X checks, observed reset values) but no independent model matched | The bench ran. It is **not** proof the DUT is correct; add a model or a reference |
| **unproven · user VIP** | AXI4 burst / ACE / CHI / PCIe / CXL / UCIe / DDR / USB / MIPI port set | No pin-level golden is invented; attach your VIP |
| **refuse** | No port list; VHDL entity; interface/modport ports; unpacked array ports | No bench is generated; the reason is returned |

Intake accepts **RTL** (Verilog-1995/2001, SystemVerilog, parameterised widths, typedef ports, multi-clock, inout) and **specifications** (`.md`, `.txt`, `.docx`, `.pdf` via `pypdf`) that list ports as `input [7:0] data`, `data: input, 8-bit`, or a markdown table. A spec-derived bench is compiled against a generated port stub and labelled `from spec`; it is never simulated as proof because there is no RTL. When RTL **and** a spec document are selected, the RTL is the DUT and the spec's numbered requirements drive the checker (the model sees the requirements, not the RTL); the claim label does not change until Auto-Verify kills a mutant with that checker. One file with several modules benches the **first module with ports** and says so. Register fields are never invented (RAL only from a user CSR list).

Proof ladder (`python scripts/prove_designs.py` from `backend/`): 21 golden DUTs compile, PASS, and kill a mutant; 10 RTL styles are admitted and run; 4 specs compile against stubs; 7 negatives carry the right label.

**Default LLM (Community):** `chipsutra-vlsi:3b` via Ollama — see [models/chipsutra-vlsi](../models/chipsutra-vlsi/README.md).

Optional cloud LLMs (Anthropic/OpenAI/Emergent) are **supported when configured** but are not required.

## Analysis & debug

| Feature | Status | Notes |
|---------|--------|-------|
| Coverage upload parser | ✅ | Regex on `.rpt/.log/.txt/.csv`; optional project persist |
| Verilator native coverage | 🧪 | Sim + regression “coverage” toggle → `coverage_runs` |
| Coverage heatmap / holes | ✅ | Holes = metrics &lt; 90% |
| Coverage trends / merge | 🧪 | `GET …/coverage/trends`, `POST …/coverage/merge` |
| VCD waveform viewer | ✅ | Hierarchy/search/zoom/cursor; not full Verdi/DVE |
| CDC / RDC analyzer | 🧪 | Heuristic + optional Yosys JSON — Project **CDC** button |
| Assertion debug (dedicated) | 📋 | Use **debug** + formal property table |
| Auto test from holes (closed loop) | 📋 | Manual: run module then sim |
| Run manifests | ✅ | Tool versions + argv + input hashes on sim/formal |
| Lint policy / waivers | ✅ | `chipsutra.lint.json`; reason + owner required |

## Simulation & formal

| Feature | Status | Notes |
|---------|--------|-------|
| Verilator lint | ✅ | Streaming logs |
| Verilator compile + run + VCD | ✅ | Block-level Pure SV; UVM is **not** run on Verilator (vendor sim export) |
| Sim seed / coverage flags | ✅ | UI + API |
| SymbiYosys formal | 🧪 | Prefer OSS CAD Suite Yosys ≥ 0.35 in Docker |
| Formal property table + CEX VCD | ✅ | When SBY produces traces |
| Seeded regression matrix | ✅ | Parallel workers 1–4; max 20 cells; trends endpoint |
| Yosys synthesis / equivalence | 🧪 | Synth + internal equiv; exports `synth.json` / netlist |
| eqy LEC | 🧪 | Needs `eqy` on PATH; else falls back to Yosys equiv + note |
| OpenSTA scaffold | 🧪 | Generates SDC+TCL; full STA needs liberty (not included) |
| Open Lab pipeline | 🧪 | One-click lint→sim→synth→STA via `POST /api/lab/stream` + UI; STA mocks without `.lib` |
| cocotb scaffold + runner | 🧪 | Scaffold + `POST /cocotb/stream`; mock if tools missing |
| Questa / VCS / Xcelium | ❌ | Enterprise roadmap |

## Sign-off evidence record

Every closed-loop Generate that reaches a sim run stores a hash-stamped evidence record on the generation (`learning.signoff_record`). That is the Pure SV path with RTL attached — skeleton-engine generations included, since a skeleton bench still gets simulated. Spec-source benches (no RTL) and UVM output produce no record. It answers *"can I trust this PASS?"* with provenance instead of prose.

| Field | What it pins |
|-------|--------------|
| `artifacts` | SHA-256 per RTL and TB file, plus one `combined_digest` over the set |
| `simulator` | Engine, version, provenance, and `is_tool_of_record` (true only for VCS/Xcelium/Questa/Riviera/DSim) |
| `runs.sim` | pass/fail, seeds, sim-log SHA and size |
| `runs.mutation` | kill rate, killed/survived/invalid/total |
| `gates` | `g_compile`, `g_sim`, `g_claim`, `g_independent_checker`, `g_tool_of_record`, `g_mutation`, `g_coverage`, `g_formal` — each pass/fail/missing and whether it is **required** |
| `waivers` | gate, owner, reason, expiry, and whether the waiver is `valid` |
| `decision` | `PASS` / `CONDITIONAL_PASS` / `FAIL` plus the exact blocker and condition text |
| `signature` | named human acceptance; void until signed |
| `record_id` | `sha256:` over the canonical JSON of everything above (signature included) |

**Two profiles.** `readiness` (default) = OSS/laptop evidence on Verilator; coverage and formal are conditions, not blockers. `signoff` requires a commercial simulator of record, coverage data, and a mutation run — any of those missing is a blocker.

**Waivers are auditable.** A waiver without an owner, without a reason, or past its expiry is inert and does not move the verdict. Restating waivers re-stamps the record and voids any prior signature, so a verdict change is always visible in the hash.

**Nothing here is vendor sign-off.** A Verilator run fails `g_tool_of_record` by construction, and the report says so in the statement block. Signing an OSS-evidence record returns an explicit warning that it is internal acceptance, not a tapeout certificate.

| Endpoint | Purpose |
|----------|---------|
| `GET /api/generations/{id}/signoff-record` | Record + integrity check (`record_id_matches`, problems) + `signature_ok` |
| `POST /api/generations/{id}/signoff-record/waivers` | Restate verdict with waivers (rejects ownerless/expired) |
| `POST /api/generations/{id}/signoff-record/sign` | Human acceptance (refuses a `FAIL` record) |
| `GET /api/generations/{id}/signoff-report.md` | Reviewer-readable markdown report |

## Platform

| Feature | Status | Notes |
|---------|--------|-------|
| Docker Compose self-host | ✅ | Mongo + Ollama + backend + frontend |
| Local disk storage | ✅ | Default |
| Google OAuth | 🧪 | Optional |
| Workspaces / roles | ✅ | |
| GitHub Actions template | ✅ | Webhook AI review = stub |
| Email verification / quotas | ✅ | Off by default (`FREE_DAILY_QUOTA=0`) |
| Model learning loops | ✅ | Experience log + fail→fix pairs + exemplar memory in the next prompt. Human **promote if it kills** (mutant required) saves a golden for that port signature. QLoRA export when ~200 pairs (`GET /api/learning/status`, Reports → Model learning) |

## Design scope claims

| Scope | Community reality |
|-------|-------------------|
| Block / IP | ✅ Strong fit |
| Subsystem / SoC | 🧪 LLM context limits; split designs |
| Chiplet / multi-die | 🧪 Templates + prompts; not full system TB |
| “Any design, zero review” | ❌ Always engineer-in-the-loop |

## Quality tiers (Ollama)

| Model | Status | Typical use |
|-------|--------|-------------|
| `chipsutra-vlsi:1.5b` | ✅ | Fast drafts, low RAM |
| `chipsutra-vlsi:3b` | ✅ **Default** | Daily verification copilot |
| `chipsutra-vlsi:7b` | ✅ | Heavier UVM/SVA |
| Cloud Claude/GPT | ✅ Optional | Higher quality when keys set |

Update this file when a feature moves from 🧪 → ✅ or ships as 📋.
