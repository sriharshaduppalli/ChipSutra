# ChipSutra Lint Rules Catalogue

Published built-in rule count: **10**.

Customers can load additional BYOL JSON/YAML/Python rule packs at zero cost via
`CHIPSUTRA_RULE_PACKS=/path/to/pack.json` and disable specific IDs via
`CHIPSUTRA_RULES_OFF=CS-RTL-003`.

| Rule ID | Pack | Severity | Target | Summary |
|---|---|---|---|---|
| `CS-RTL-001` | `chipsutra.rtl` | `warning` | `rtl` | Sequential `always_ff` blocks should use non-blocking (`<=`) assignments |
| `CS-RTL-002` | `chipsutra.rtl` | `warning` | `rtl` | Avoid legacy `#delay` constructs inside synthesizable RTL |
| `CS-RTL-003` | `chipsutra.rtl` | `info` | `rtl` | Prefer SystemVerilog `always_ff`/`always_comb` over legacy `always @(*)` |
| `CS-SEC-001` | `chipsutra.security` | `error` | `any` | Disallow absolute host path traversal in `$readmemh`/`$readmemb`/`$fopen` |
| `CS-SVA-001` | `chipsutra.sva` | `error` | `any` | Disallow tautological `assert property (... 1'b1)` assertions |
| `CS-SVA-002` | `chipsutra.sva` | `warning` | `sva` | Clocked SVA properties should guard reset with `disable iff` |
| `CS-TB-001` | `chipsutra.tb` | `error` | `tb` | Disallow self-comparing tautologies (`sig === sig`) in scoreboards |
| `CS-TB-002` | `chipsutra.tb` | `error` | `tb` | Disallow vacuous `function bit check(); return 1; endfunction` |
| `CS-TB-003` | `chipsutra.tb` | `warning` | `tb` | Testbench must terminate cleanly via `$finish` |
| `CS-TB-004` | `chipsutra.tb` | `error` | `tb` | Disallow `$system` shell execution inside untrusted testbenches |
