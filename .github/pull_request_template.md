## What and why

<!-- One or two sentences: what changes, and the problem it solves. Link the issue. -->

## Verification impact

- [ ] Does not change what a generated bench **claims** (golden / unproven / refuse)
- [ ] Does not weaken a lint, sim, mutation or sign-off gate
- [ ] If it does either of the above, it is explained here and covered by a test

## Test plan

- [ ] `python scripts/run_offline_tests.py` (or the affected test files) passes
- [ ] `python scripts/check_no_debris.py`, `python scripts/check_secrets.py`, `python scripts/check_external_names.py`, `python scripts/check_workflows.py` and `python scripts/gen_rules_doc.py --check` pass
- [ ] UI change: screenshot attached
- [ ] Docs updated (`docs/SUPPORTED_FEATURES.md`, `CHANGELOG.md`) where behaviour changed

## Risk

<!-- What could break, and how to roll back. "None" is a valid answer for docs-only PRs. -->
