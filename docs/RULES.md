# ChipSutra Lint Rules Catalogue

Published built-in rule count: **24**.

Customers can load additional BYOL JSON/YAML/Python rule packs at zero cost via
`CHIPSUTRA_RULE_PACKS=/path/to/pack.json` and disable specific IDs via
`CHIPSUTRA_RULES_OFF=CS-RTL-003`.

| Rule ID | Pack | Severity | Target | Summary |
|---|---|---|---|---|
| `CS-FCOV-001` | `chipsutra.fcov` | `warning` | `fcov` | Covergroup needs a sampling event or an explicit `.sample()` call |
| `CS-FCOV-002` | `chipsutra.fcov` | `warning` | `fcov` | Covergroup must be constructed (`cg = new;`) to report coverage |
| `CS-FCOV-003` | `chipsutra.fcov` | `info` | `fcov` | Prefer explicit bins over automatic bins on coverpoints |
| `CS-RTL-001` | `chipsutra.rtl` | `warning` | `rtl` | Sequential `always_ff` blocks should use non-blocking (`<=`) assignments |
| `CS-RTL-002` | `chipsutra.rtl` | `warning` | `rtl` | Avoid legacy `#delay` constructs inside synthesizable RTL |
| `CS-RTL-003` | `chipsutra.rtl` | `info` | `rtl` | Prefer SystemVerilog `always_ff`/`always_comb` over legacy `always @(*)` |
| `CS-RTL-004` | `chipsutra.rtl` | `warning` | `rtl` | No `full_case` / `parallel_case` synthesis pragmas (sim/synth mismatch) |
| `CS-RTL-005` | `chipsutra.rtl` | `info` | `rtl` | `$display`/`$write`/`$monitor` in RTL are ignored by synthesis |
| `CS-RTL-006` | `chipsutra.rtl` | `warning` | `rtl` | No `real`/`shortreal`/`realtime` variables in synthesizable RTL |
| `CS-RTL-007` | `chipsutra.rtl` | `info` | `rtl` | `initial` blocks in RTL are FPGA power-up values at best; ASIC synthesis drops them |
| `CS-SEC-001` | `chipsutra.security` | `error` | `any` | Disallow absolute host path traversal in `$readmemh`/`$readmemb`/`$fopen` |
| `CS-SVA-001` | `chipsutra.sva` | `error` | `any` | Disallow tautological `assert property (... 1'b1)` assertions |
| `CS-SVA-002` | `chipsutra.sva` | `warning` | `sva` | Clocked SVA properties should guard reset with `disable iff` |
| `CS-SVA-003` | `chipsutra.sva` | `warning` | `sva` | Label every concurrent `assert`/`assume`/`cover property` |
| `CS-SVA-004` | `chipsutra.sva` | `warning` | `sva` | No unbounded `[n:$]` / `s_eventually` inside a simulated `assert property` |
| `CS-SVA-005` | `chipsutra.sva` | `warning` | `sva` | No implication (`|->`, `|=>`) inside `cover property` (vacuous hits) |
| `CS-SVA-006` | `chipsutra.sva` | `info` | `sva` | Give `assert property` an `else $error(...)` fail action |
| `CS-TB-001` | `chipsutra.tb` | `error` | `tb` | Disallow self-comparing tautologies (`sig === sig`) in scoreboards |
| `CS-TB-002` | `chipsutra.tb` | `error` | `tb` | Disallow vacuous `function bit check(); return 1; endfunction` |
| `CS-TB-003` | `chipsutra.tb` | `warning` | `tb` | Testbench must terminate cleanly via `$finish` |
| `CS-TB-004` | `chipsutra.tb` | `error` | `tb` | Disallow `$system` shell execution inside untrusted testbenches |
| `CS-TB-005` | `chipsutra.tb` | `error` | `tb` | UVM component constructors must call `super.new(name, parent)` |
| `CS-TB-006` | `chipsutra.tb` | `warning` | `tb` | Avoid `#0` zero-delay race workarounds |
| `CS-TB-007` | `chipsutra.tb` | `info` | `tb` | Prefer `$urandom`/`randomize()` over `$random` for seed stability |
