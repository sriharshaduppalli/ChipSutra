# Sign-off Evidence Model

**Purpose:** make a ChipSutra result *auditable*. Sign-off is not a PASS message — it is a
record that a specific RTL, with a specific bench, on a specific simulator, with specific
seeds, under specific gates, with owned waivers, reproduces the same result.

Implementations: `backend/signoff_evidence.py` (record), `backend/closed_loop.py` (emission),
`backend/server.py` (API), `backend/signoff.py` (readiness tiles, unchanged).

Last updated: 2026-12-12

---

## 1. The three pillars

| Pillar | Question it answers | Where it lives |
|--------|---------------------|----------------|
| **Tool of record** | Who produced this result, at what version? | `record.simulator` + `g_tool_of_record` |
| **Metric of record** | What was covered and what survived mutation? | `record.runs.coverage`, `record.runs.mutation` |
| **Evidence chain** | Can I re-run it and get the same answer? | `record.artifacts`, `record.runs.sim.seeds`, `record.reproduce`, `record.record_id` |

A record that satisfies all three is *signable*. A record that satisfies only the third is
*readiness evidence* — useful, honest, and explicitly not tapeout.

---

## 2. What gets stamped

```text
chipsutra_signoff_record: "1.0"
created_at, project_id, generation_id
design      { dut, top_module, level, protocol, claim }
artifacts   { rtl:[{path, sha256, bytes}], tb:[...], combined_digest }
simulator   { engine, version, commercial, is_tool_of_record, provenance }
runs        { compile, sim{pass,seeds,log_sha256}, mutation{kill_rate,...}, coverage, formal }
gates       [ {id, required, status, detail} x7 ]
waivers     [ {id, gate, owner, expires, valid, problems} ]
decision    { status, profile, blockers[], conditions[], meaning }
signature   { signed_by, signed_at, note }
record_id   "sha256:" + hash(canonical JSON of everything above, incl. signature)
```

`record_id` covers the signature, so **signing must re-stamp**. `verify_record()` catches:
content edited after stamping, artifact list edited, a commercial simulator marked
non-commercial (or vice versa), and a `PASS` that no human has signed.

---

## 3. Gates

| Gate | Required in `readiness` | Required in `signoff` | Passes when |
|------|------------------------|----------------------|-------------|
| `g_compile` | yes | yes | elaboration succeeded |
| `g_sim` | yes | yes | sim PASS on the clean DUT |
| `g_claim` | yes | yes | bench claim is golden/proven/promoted, not unproven or refuse |
| `g_independent_checker` | no | **yes** | checker source is independent of the RTL: golden_class, reference_rtl, spec_derived, spec_model_validated or confirmed_intent (not model_from_rtl, spec_model_unvalidated or x_check_only) |
| `g_tool_of_record` | no | **yes** | engine is VCS / Xcelium / Questa / Riviera / DSim |
| `g_mutation` | no | **yes** | kill rate ≥ 0.8 over ≥ 3 mutants |
| `g_coverage` | no (yes at IP+) | **yes** | overall ≥ 70% with a named source |
| `g_formal` | no (yes at subsystem+) | **yes** | prover returned pass/proven |

A `FAIL` on a **required** gate is a blocker. A `FAIL` on an optional gate is a condition.
An unproven bench claim is a blocker in both profiles: a sim PASS on an unproven bench only
proves the bench ran.

---

## 4. Waivers

A waiver moves a failing required gate from *blocker* to *condition* — but only if it has:

- a gate id,
- an owner,
- a reason,
- a **future** expiry.

Otherwise it is inert (`valid: false`) and the blocker stands. Restating waivers re-stamps
the record and **voids any prior signature**, so a verdict change without new simulation
evidence is always visible in the hash and the audit trail.

---

## 5. Design level ladder

`LEVELS` raises required evidence with scope. Today the record can *express* the ladder; the
product can only *supply* block-level evidence.

| Level | Coverage required | Formal required | Evidence ChipSutra can supply today |
|-------|-------------------|-----------------|-------------------------------------|
| Block | no | no | **Yes** — lint, sim, mutation, scenarios |
| IP | yes | no | Partial — coverage parsing exists, closure loop immature |
| Subsystem | yes | yes | No — no multi-agent env or coherency model |
| SoC | yes | yes | No — no co-sim, UPF, or GL/SDF |
| Chiplet | yes | yes | No — protocol skeletons only, no die-to-die VIP |
| Inter-chiplet | yes | yes | No — concept only |

The gate function raises the bar; it never pretends block evidence covers a subsystem.

---

## 6. API

| Endpoint | Behaviour |
|----------|-----------|
| `GET /api/generations/{id}/signoff-record` | Record + `integrity.record_id_matches` + problems + `signature_ok` + `decision` + `tool_of_record` |
| `POST /api/generations/{id}/signoff-record/waivers` | Validate then restate; rejects ownerless, reasonless, or expired waivers (400) |
| `POST /api/generations/{id}/signoff-record/sign` | Requires a named person; **refuses a `FAIL` record** (400); warns when not a vendor tool of record |
| `GET /api/generations/{id}/signoff-report.md` | Reviewer-facing markdown: provenance, artifact SHAs, gate table, blockers, statement |
| `GET /api/projects/{pid}/signoff` | **Project verdict** (see below) + the readiness board as supporting evidence |
| `GET /api/projects/{pid}/signoff.zip` | ZIP: `signoff.json`, `readiness_board.json`, `signoff_report.md`, and every `records/<dut>.json` + `.md` |

Records are emitted automatically by `run_closed_loop` and stored at
`generation.learning.signoff_record`. That covers the Pure SV path with RTL attached —
including skeleton-engine generations, since a skeleton bench still gets a sim run. No record
is produced when there is no RTL (spec-source benches compile against a port stub and the sim
gate is skipped) or when the methodology is UVM (not executed on Verilator); the endpoint
returns `available: false` with the reason.

### The project verdict

There used to be two sign-off surfaces that never spoke: a soft readiness board (tiles plus a
0–100 score that could never fail) and the hash-stamped records holding the real gates. A
customer asking "can I sign this?" got two answers.

`aggregate_project_verdict()` reconciles them. The rules:

| Rule | Why |
|------|-----|
| Records are authoritative; the board is supporting evidence | Only the record has hashes, gates and waivers |
| The worst record decides | Never `PASS` while any design is `FAIL` |
| An unsigned `PASS` degrades to `CONDITIONAL_PASS` | No human has accepted it yet |
| No records at all is `NO_EVIDENCE`, never `PASS` | Absence of evidence is not evidence |
| A Verilator record never reaches clean `PASS` | It is not a tool of record |

The ZIP ships the records themselves. Previously it shipped only the board and the older
community evidence pack, so the download contained the one artifact that cannot fail and
none that can be audited.

---

## 7. Worked example

`alu4`, Pure SV skeleton bench, Verilator, seed 1, kill rate 1.0 over 2 mutants:

| Profile | Decision | Why |
|---------|----------|-----|
| `readiness` | `CONDITIONAL_PASS` | verilator not a tool of record; 2 mutants < 3; no coverage |
| `signoff` | `FAIL` | those three become blockers |

Same run, same hashes, two honest verdicts. That difference *is* the product's credibility:
the tool tells you which question you actually answered.

---

## 8. What this does not do

- It does not make Verilator a sign-off simulator. `g_tool_of_record` fails by construction.
- It does not invent coverage numbers. Missing coverage is `missing`, never `0%→pass`.
- It does not let a waiver hide a hole — waivers expire, need owners, and are re-hashed.
- It does not sign itself. A `PASS` is `signature_ok: false` until a named human accepts it.
- It does not certify a tapeout. The statement block says so on every report.

**Next gaps to close, in order:** coverage closure loop wired to the record → commercial
simulator adapter (`sim_adapter.py`) producing real tool-of-record evidence → subsystem
multi-agent evidence.
