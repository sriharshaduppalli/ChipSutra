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
