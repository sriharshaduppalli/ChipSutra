"""Unit tests for scripts/check_workflows.py across real and synthetic workflows."""
from __future__ import annotations

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "check_workflows",
    Path(__file__).resolve().parents[2] / "scripts" / "check_workflows.py",
)
check_workflows = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check_workflows)


def test_all_repo_workflows_pass_security_and_hygiene():
    assert check_workflows.check_directory() == []


def test_rejects_missing_permissions_timeout_and_concurrency():
    bad = """
name: Bad
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
"""
    errs = "\n".join(check_workflows.check_workflow_text("bad.yml", bad))
    assert "missing top-level `permissions`" in errs
    assert "missing top-level `concurrency`" in errs
    assert "timeout-minutes" in errs


def test_rejects_deprecated_node20_actions_and_write_all():
    bad = """
name: Old
on: [push]
permissions: write-all
concurrency: ci
jobs:
  build:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v4
"""
    errs = "\n".join(check_workflows.check_workflow_text("old.yml", bad))
    assert "write-all" in errs
    assert "deprecated Node-20 action `actions/checkout@v4`" in errs


def test_rejects_untrusted_expression_in_run_and_allows_env():
    injected = """
name: Inj
on: [pull_request]
permissions:
  contents: read
concurrency: ci
jobs:
  check:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - run: echo "${{ github.event.pull_request.title }}"
"""
    errs = "\n".join(check_workflows.check_workflow_text("inj.yml", injected))
    assert "unsafe shell expression" in errs

    safe = """
name: Safe
on: [pull_request]
permissions:
  contents: read
concurrency: ci
jobs:
  check:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - env:
          TITLE: ${{ github.event.pull_request.title }}
        run: printf '%s\\n' "$TITLE"
"""
    assert check_workflows.check_workflow_text("safe.yml", safe) == []


def test_reusable_workflow_call_does_not_require_top_level_concurrency():
    reusable = """
name: Reusable
on:
  workflow_call:
permissions:
  contents: read
jobs:
  lint:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v7
"""
    assert check_workflows.check_workflow_text("reusable.yml", reusable) == []
