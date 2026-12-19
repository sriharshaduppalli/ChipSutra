# Repository plan: production and enterprise readiness

Audited 13 Dec 2026 against the tree as it stands after the P0 work. Every number below was
measured, not estimated.

**Current shape:** 83 backend modules (1.27 MB of Python), 82 test files, 6,606-line
`server.py`, 110 endpoints, 24 docs, 23 backend scripts, 18 root scripts.

---

## 1. What is actually wrong

### 1.1 `server.py` is a monolith on the critical path

| Metric | Value |
|---|---|
| Lines | 6,606 |
| Bytes | 324,665 |
| Endpoints | 110 |
| Dedicated tests | 0 (four test files import it, none target it) |

Resource groups, measured from the route decorators:

| Group | Count | Group | Count |
|---|---|---|---|
| projects | 34 | formal | 3 |
| generations | 12 | templates / tb / generate | 2 each |
| auth | 9 | simulate / waveform / lab | 2 each |
| workspaces | 8 | telemetry / synth / regress | 1 each |
| orgs | 7 | waitlist / users / sta / kg / health | 1 each |
| ci | 4 | | |

34 project endpoints in one function scope means any change to project handling reviews as a
6,600-line diff. This is the single biggest drag on safe change.

### 1.2 Duplicated helpers (measured)

Genuine duplicate *implementations*:

| Helper | Copies | Verdict |
|---|---|---|
| `_now()` | `job_events.py`, `learning_loop.py`, `orgs.py` | **Merge.** Byte-identical: `datetime.now(timezone.utc).isoformat()`. |
| `_int()` | `dv_user_config.py`, `reg_hjson.py`, `tb_ral.py` | **Merge.** Three tolerant int parsers. |
| `_ports_brief()` | `tb_model_fill.py`, `tb_spec_fill.py` | **Merge.** Mine, and they already differ (`"  "` vs `" "` spacing). |
| `_port_names()` | `dv_planner.py`, `tb_review.py`, `tb_scale_emit.py` | **Review** — likely three different intents. |
| `_norm()` | `dv_trace.py`, `formal_props.py` | **Review** — normalisation differs by domain. |

**Same name, different behaviour — do NOT merge, rename instead:**

```python
# dv_verify.py
def _safe_name(name, fallback):          # appends .sv, keeps dots/dashes
    n = re.sub(r"[^A-Za-z0-9_.\-]", "_", name or fallback)
    if not n.endswith((".v", ".sv")): n += ".sv"
    return n

# sim_adapter.py
def _safe_name(name, idx):               # basename only, always .sv
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(name or "").name)
    return cleaned or f"f{idx}.sv"
```

Different signatures and different guarantees. Merging them would change filenames passed to
Verilator. Rename to `safe_source_name()` and `safe_basename()` and leave the behaviour alone.

**Name collisions that are actually a hazard:**

`checker_is_independent` exists in two modules with **incompatible signatures and semantics**:

```python
# bench_claim.py
def checker_is_independent(checker_source: str) -> bool:
    return checker_source in ("golden_class", "spec_derived")

# tb_staged.py
def checker_is_independent(sv: str) -> bool:
    return not _DUT_AS_EXPECTED.search(sv or "")
```

One takes a provenance label, the other takes SV text. Both return bool. An import mistake
would type-check nowhere and silently produce the wrong answer. Rename one.

**Not duplicates, despite the name:**

`put_object` / `get_object` / `init_storage` appear in both `server.py` and
`storage_provider.py`, but `server.py`'s copies are three-line delegates to the abstraction.
That is a correct facade — leave it.

### 1.3 Dev debris (local-only, not committed)

`backend/storage/` root holds 21 files that belong to no runtime path:

```
axi_repair_debug.sv      eval_axi_final.log       eval_full_run.log
eval_gapclose.log        eval_knowledge_check.log eval_rerun3.log
rag_embedder_trial.json  rag_embedder_trial.md    rescore_uvm_multi.py
rescore_uvm_repair.py    run_sim_check.py         sim_check.log
uvicorn8001.err.log      uvicorn8001.out.log      uvm_check.log
uvm_gen_check.py         uvm_gen_multi.py         uvm_gen_probe.py
uvm_multi.log            uvm_probe.log            verify_repaired_samples.py
```

**Correction, verified:** `backend/storage/` is covered by `.gitignore:51`, so none of this is
committed. A fresh clone is clean. This is local litter that pollutes code search and greps on
a working machine — not a repo defect. Lower priority than the plan originally implied; a
`.gitignore` guard plus a documented `make clean` is sufficient.

`f2.log` (a 14 KB CI log) *was* untracked-but-present at repo root during this session; it was
deleted. It is not in git either.

### 1.4 Docs and scripts have drifted into overlap

24 docs, with clear pairs:

| Overlapping | Action |
|---|---|
| `AUTOMATED_SETUP.md` + `AUTOMATION.md` | Merge into one `SETUP.md` |
| `DOCKER_PULL_TROUBLESHOOTING.md` + `DOCKER_WINDOWS_TROUBLESHOOTING.md` | Merge into `TROUBLESHOOTING.md` |
| `ENHANCEMENTS.md` + `WEEKS_PLAN.md` + `LEARNING_PLAN.md` | Consolidate into one roadmap |
| `LLM_ACCURACY.md` + `LLM_SYNC.md` | Keep both; they answer different questions |

Root `scripts/` has four competing setup entry points: `setup.sh`, `setup-windows.ps1`,
`setup-native-windows.ps1`, `bootstrap.{sh,ps1}` — plus `ChipSutra-Local.bat` and
`chipsutra-local.ps1` at root.

14 backend scripts overlap in purpose:

```
dv_eval_suite.py    eval_llm_vs_premium.py   eval_model_lane.py   eval_rag_embedders.py
eval_sv_vs_uvm_quality.py   eval_tb_quality.py   prove_designs.py   review_sample_designs.py
run_mutation_bench.py   run_nightly_bench.py   smoke_counter_tb.py   time_tb_path.py
trial_tb_generation.py   e2e_user_review.py
```

### 1.5 No generic extension point for lint rules

Lint gates are hardcoded Python across `sva_lint`, `fcov_lint`, `fpga_lint`,
`tb_class_lint`, `checker_lint`. A customer cannot add a rule, cannot set severity, and
cannot see a published rule count. (See the AsFigo analysis: this is their entire wedge.)

---

## 2. Target structure

```
backend/
  app/
    __init__.py            # FastAPI app factory: middleware, routers, startup
    deps.py                # get_current_user, require_project, require_org
    routers/
      auth.py              # 9 endpoints
      projects.py          # 34
      generations.py       # 12
      generate.py          # generate/stream, jobs, resume
      simulate.py          # simulate, waveform, lab
      signoff.py           # signoff, records, waivers, reports
      orgs.py              # 7
      workspaces.py        # 8
      ci.py                # 4
      admin.py             # telemetry, health, users, waitlist
    schemas.py             # pydantic models, currently inline in server.py
  core/
    timeutil.py            # now_iso()            <- one copy
    numbers.py             # as_int(), as_float()  <- one copy
    names.py               # safe_name(), safe_id() <- one copy
    sv.py                  # ports_brief(), port_names()
  engine/                  # verification core (unchanged names)
    tb_skeleton.py  tb_dut_goldens.py  tb_uvm_skeleton.py  tb_class_lint.py
    tb_model_fill.py  tb_spec_fill.py  tb_staged.py  tb_promote.py
    dv_verify.py  dv_sandbox.py  dv_mutation.py  closed_loop.py
    coverage_parse.py  signoff_evidence.py  bench_claim.py
  rules/                   # NEW: generic lint extension point
    registry.py  schema.py  builtin/  packs/
  server.py                # thin shim: `from app import create_app; app = create_app()`
```

`server.py` staying as a shim matters: `uvicorn server:app`, every Dockerfile, and four test
files keep working untouched.

---

## 3. Sequenced work

Ordered so each step is independently shippable and reviewable as its own PR.

### Phase 0 — hygiene (1 PR, ~1 hour, zero risk)

1. Delete the 21 debris files in `backend/storage/` and `f2.log`.
2. Delete `test_result.md` (stale scratch output at root).
3. Add `.gitignore` entries: `*.log`, `backend/storage/*.log`, `backend/storage/*.json` except
   tracked fixtures.
4. Add a `scripts/check_no_debris.py` guard so this cannot recur, wired into CI.

**Why first:** it shrinks every later diff and makes code search usable.

### Phase 1 — shared primitives (1 PR, ~2 hours)

1. Create `backend/core/{timeutil,numbers,names,sv}.py`.
2. Replace the six duplicate helper sets. Each replacement is mechanical and covered by
   existing tests.
3. Rename the colliding `tb_staged.checker_is_independent` → `checker_not_circular(sv)`.
4. Add a test that asserts no two modules define a public function of the same name with
   different signatures.

**Why before the split:** the routers will import these; doing it first avoids duplicating
them into 10 files.

### Phase 2 — router split (1 PR, staged into 3 commits)

This is the big one. Do it mechanically, not by rewriting logic.

1. Create `app/__init__.py` with `create_app()`; move middleware, CORS, startup, and indexes.
2. Move `deps.py` first (`get_current_user`, `require_project`, `require_org`, `_rate_limit`).
3. Move routers **one resource group at a time**, projects last (it is the biggest). Each move:
   - cut the decorated functions into the router file
   - import from `deps` and `schemas`
   - keep the same path and response shape
4. Reduce `server.py` to the shim.
5. Add `tests/test_router_wiring.py` asserting the route count and a sample of paths per
   router — so a lost endpoint fails the build.

**Review strategy:** this PR must be reviewable as "moves only". Any behavioural change hides
a bug. Run the full suite after each commit.

**Enterprise payoff:** named ownership (`CODEOWNERS` per router), smaller blast radius, and the
first realistic path to testing the API surface.

### Phase 3 — generic rule packs (1 PR, the AsFigo lesson)

1. `rules/schema.py` — a rule is `{id, severity, enabled, check, message, doc_url, pack}`.
2. `rules/registry.py` — loads built-in rules plus any `*.py`/`*.json` pack from
   `CHIPSUTRA_RULE_PACKS` (colon-separated dirs).
3. Migrate the existing hardcoded checks in `sva_lint` / `fcov_lint` / `tb_class_lint` into
   built-in packs, one domain per file. Behaviour must not change — the existing tests are
   the contract.
4. Every finding carries `rule_id` + `pack`, so a waiver can target a specific rule.
5. Generate `docs/RULES.md` from the registry (id, severity, pack, one-line description), and
   fail CI if the file is stale. This is the published rule count.
6. `CHIPSUTRA_RULES_OFF=RULE_ID,...` to disable, mirroring the AsFigo config semantics.

**Enterprise payoff:** a customer's guidelines become importable, and waivers become
per-rule instead of per-gate — which is what a DV lead actually needs at sign-off.

### Phase 4 — docs consolidation (1 PR, ~3 hours)

1. Merge the two setup docs and the two Docker troubleshooting docs.
2. Consolidate `ENHANCEMENTS.md` + `WEEKS_PLAN.md` + `LEARNING_PLAN.md` into `ROADMAP.md`.
3. Add `docs/PRICING.md`: what is free, what is paid, stated as "no per-seat EDA licence".
4. Add `docs/ARCHITECTURE.md`: one diagram, the module map, and the request path.
5. Reduce root scripts to: `setup.{sh,ps1}` → delegates, `bootstrap.*` → delegates,
   delete `chipstura-local.ps1` and `ChipSutra-Local.bat` in favour of one entry point.

### Phase 5 — enterprise readiness (separate PRs, each substantial)

| Item | Why it blocks enterprise | Scope |
|---|---|---|
| `CODEOWNERS` per router | Procurement asks who owns what | Trivial |
| Structured logging + request IDs | No incident is debuggable today | Medium |
| Security audit log | Every questionnaire asks for it | Medium |
| Mongo backup + restore drill | Data loss story is absent | Medium |
| Schema migrations | First breaking change becomes a manual repair | Medium |
| Per-org encryption at rest | Customer RTL protection in the MSA | Large |
| SSO (SAML/OIDC) | Blocks tier-1 entirely | Large |
| `server.py` endpoint tests | 110 endpoints, zero direct tests | Medium |

---

## 4. What NOT to restructure

| Keep as is | Reason |
|---|---|
| `tb_skeleton.py` (98 KB), `tb_dut_goldens.py` (63 KB) | Large, but each is a coherent emitter with tests. Splitting them buys nothing but churn. |
| `storage` facade in `server.py` | Correct delegation, not a duplicate. |
| Module-level function style | The codebase is consistent; converting to classes would churn 83 files for no behaviour. |
| Verilator-only closed loop | Deliberate. Do not widen to match a linter vendor. |

---

## 5. Definition of done

- `server.py` under 100 lines, purely a shim
- No module defines a helper that another module already defines
- Zero untracked debris in `backend/storage/`
- `docs/RULES.md` generated, with a real published count
- A customer can add a lint rule without touching our Python
- Docs: one setup path, one troubleshooting page, one roadmap, one pricing page
- Full suite green, including from a clean clone on Linux

---

## 6. Honest risk notes

- **Phase 2 is where bugs will hide.** Moving 110 endpoints by hand will drop or rename
  something. The route-count test is not optional, and the split should land as 3 commits.
- **Phase 3 changes lint behaviour if done carelessly.** The migration must be
  behaviour-preserving; existing tests are the only proof.
- **Phases 0–1 are pure win** and can ship today. Phases 4–5 are weeks.
- None of this makes the product more capable. It makes it maintainable, ownable, and
  defensible in procurement — which is a different axis from the verification features.
