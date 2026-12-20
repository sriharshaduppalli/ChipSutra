# Contributing to ChipSutra

Full setup and domain guidance: **[docs/CONTRIBUTOR_GUIDE.md](./docs/CONTRIBUTOR_GUIDE.md)**.
This page is the short contract every pull request follows.

## Workflow

1. Open an issue first for anything larger than a bug fix or docs change.
2. Branch from `main`: `feat/…`, `fix/…`, `docs/…`, `chore/…`.
3. Keep one concern per PR. Stack PRs rather than mixing a refactor with a behaviour change.
4. Fill in the PR template, including **Verification impact**.
5. `main` is protected: changes land through a PR with green CI (`validate`, `frontend-build`, `golden-rtl`).

## Before you push

Install the versioned pre-commit hook once after cloning:

```bash
python scripts/install_git_hooks.py        # runs debris, secret, source and workflow guards on commit
```

Manual pre-PR validation:

```bash
python scripts/run_offline_tests.py        # backend suite, no network
python scripts/check_no_debris.py          # no logs or scratch files
python scripts/check_secrets.py            # no credential-shaped strings or key files
python scripts/check_workflows.py          # workflow permissions, timeouts and injection safety
python scripts/gen_rules_doc.py --check    # docs/RULES.md matches the rule registry
./scripts/validate-community.sh            # or scripts/validate-community.ps1 on Windows
```

Multi-repository CI/CD and reusable workflow standards: **[docs/REPO_STANDARDS.md](./docs/REPO_STANDARDS.md)**.

## Reuse before you write

Check these shared helpers before adding a new one. A second private copy of an existing helper will be
sent back in review.

| Need | Use |
|---|---|
| SV identifier, file basename | `core.names`: `sv_ident`, `safe_basename`, `safe_source_name` |
| Port widths, names, declarations, comment stripping | `core.sv`: `width_bits`, `port_bits`, `sv_type`, `sv_field`, `raw_decl`, `port_names`, `module_port_names`, `strip_sv_comments`, `sub_block_comments` |
| Lint patterns: scoreboard class, circular golden, identifier containing a word, reset prologue | `core.sv_patterns`: `SCOREBOARD_CLASS`, `CIRCULAR_GOLDEN`, `ident_with`, `initial_prologue`, `Block` (opener … closer with `finditer` / `search` / `findall` / `bodies` / `sub`) |
| Tolerant int / SV literal parsing | `core.numbers.as_int` |
| Layered Pure SV generator / test classes | `tb_sv_sections` |
| Run an EDA tool from an API route | `server._ToolRun` (sandboxed, timeout, SSE log) inside `server._eda_stream` (compute slot) |
| Emit an SSE frame | `server._sse` / `server._sse_log` |

Emitter and linter output is pinned byte for byte by `backend/tests/test_render_snapshots.py`. A refactor
must leave it green. If an output change is intended, regenerate with
`CHIPSUTRA_UPDATE_SNAPSHOTS=1 python -m pytest tests/test_render_snapshots.py` and explain the change in the PR.

### Regexes on user input

Linters and parsers read user-supplied SV, specs, prompts and diffs, so every pattern must run in linear
time. CodeQL (`py/redos`, `py/polynomial-redos`) checks this on every PR, and
`backend/tests/test_regex_redos.py` times each linter on crafted inputs. Avoid these shapes:

| Slow | Use instead |
|---|---|
| `\s*(?:x)?\s*` — two repeats that can match the same text | `(?:\s*x)?\s*` |
| `\w*word\w*` | `core.sv_patterns.ident_with("word")` |
| `^\s*` with `re.M` (spans blank lines) | `^[^\S\n]*` |
| Unanchored leading `[ \t]*` or `\w+` | a bounded `[ \t]{0,64}`, or start the pattern at a literal |
| `open[^)]*` | `[^()]*` or a bounded `{0,N}` window |
| `open[\s\S]*?close` (rescans to EOF from every unclosed opener) | `core.sv_patterns.Block(opener, closer)` |

When replacing a regex, add a case to `backend/tests/test_regex_equivalence.py` that compares the old
pattern with the new code.

## Non-negotiable rules

These protect the product's credibility with verification engineers and reviewers.

- **Never upgrade a claim.** A change must not turn an `unproven` bench into `golden` without an
  independent reference model and a killed mutant.
- **Never invent verification IP.** No made-up CSR maps, protocol VIP, or OVM/VMM library calls.
- **Never weaken a gate silently.** Lint, sim, mutation and sign-off gates change only with a test and
  an explanation in the PR.
- **No customer RTL, vendor tool logs, or secrets** in commits, issues or test fixtures.
- **Honest docs.** If a feature moves between Supported / Experimental / Planned, update
  [docs/SUPPORTED_FEATURES.md](./docs/SUPPORTED_FEATURES.md) and [CHANGELOG.md](./CHANGELOG.md).

## Commit messages

Imperative mood, one line under ~72 characters, optional body explaining *why*:

```
Fix UVM preamble lost by extract_sv on fenced output
```

## Licence

By contributing you agree your contribution is licensed under the repository's
[MIT + attribution licence](./LICENSE).
Contributors to the commercial edition may be asked to sign a contributor licence agreement.
