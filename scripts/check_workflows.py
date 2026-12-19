"""CI & pre-commit guard for GitHub Actions workflow security and hygiene.

Enforces across every `.github/workflows/*.yml`:
1. Valid YAML and non-empty `jobs` map.
2. Explicit top-level `permissions` (never `write-all` or wildcard write).
3. Top-level `concurrency` on every non-reusable (`workflow_call`) workflow.
4. Explicit `timeout-minutes` (1..120) on every local job (`runs-on` job).
5. No deprecated Node-20 GitHub Actions (`checkout@v1..v4`, `setup-python@v1..v5`, etc.).
6. No direct `${{ ... }}` interpolation of untrusted/user-controlled inputs
   (`inputs.*`, `github.head_ref`, PR/issue titles/bodies/comments) inside `run:`
   shell scripts — pass them via `env:` instead.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = ROOT / ".github" / "workflows"

DEPRECATED_ACTION_RE = re.compile(
    r"^(?:"
    r"actions/checkout@v[1-4]|"
    r"actions/setup-python@v[1-5]|"
    r"actions/setup-node@v[1-4]|"
    r"actions/upload-artifact@v[1-4]|"
    r"actions/upload-pages-artifact@v[1-3]|"
    r"actions/deploy-pages@v[1-4]|"
    r"actions/github-script@v[1-7]"
    r")(?:\b|$)"
)

# Expressions that must NEVER be interpolated directly into a shell `run:` block.
UNSAFE_RUN_EXPR_RE = re.compile(
    r"\$\{\{\s*(?:"
    r"inputs\.|"
    r"github\.head_ref|"
    r"github\.event\.(?:pull_request|issue|comment|review|discussion|commits|head_commit)\."
    r")[^}]*\}\}"
)


def _triggers(doc: dict[str, Any]) -> dict[str, Any] | list[str]:
    # PyYAML 1.1 parses bare `on:` as boolean True unless quoted.
    raw = doc.get("on", doc.get(True, {}))
    if isinstance(raw, str):
        return {raw: None}
    if isinstance(raw, list):
        return {k: None for k in raw}
    if isinstance(raw, dict):
        return raw
    return {}


def check_workflow_text(name: str, text: str) -> list[str]:
    errors: list[str] = []
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return [f"{name}: invalid YAML ({exc})"]

    if not isinstance(doc, dict):
        return [f"{name}: workflow root must be a YAML mapping"]

    perms = doc.get("permissions")
    if perms is None:
        errors.append(f"{name}: missing top-level `permissions` (use `contents: read`)")
    elif isinstance(perms, str):
        if perms.strip().lower() == "write-all":
            errors.append(f"{name}: top-level `permissions: write-all` is forbidden")
    elif isinstance(perms, dict):
        for scope, level in perms.items():
            if str(level).strip().lower() == "write" and scope != "contents":
                errors.append(
                    f"{name}: grant `{scope}: write` at the job level, not workflow top-level"
                )

    trig = _triggers(doc)
    is_reusable_only = set(trig.keys()) == {"workflow_call"}
    if not is_reusable_only and not isinstance(doc.get("concurrency"), (dict, str)):
        errors.append(f"{name}: missing top-level `concurrency` group")

    jobs = doc.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        errors.append(f"{name}: missing or empty `jobs` mapping")
        return errors

    for job_id, job in jobs.items():
        if not isinstance(job, dict):
            errors.append(f"{name}: job `{job_id}` must be a mapping")
            continue

        job_perms = job.get("permissions")
        if isinstance(job_perms, str) and job_perms.strip().lower() == "write-all":
            errors.append(f"{name}:{job_id}: `permissions: write-all` is forbidden")

        # Reusable-workflow caller jobs use `uses:` instead of `runs-on:` / `steps:`.
        if "uses" not in job:
            tmo = job.get("timeout-minutes")
            if not isinstance(tmo, int) or not (1 <= tmo <= 120):
                errors.append(
                    f"{name}:{job_id}: every local job must set `timeout-minutes` (1..120)"
                )

        steps = job.get("steps") or []
        for idx, step in enumerate(steps, 1):
            if not isinstance(step, dict):
                continue
            uses = str(step.get("uses") or "").strip()
            if uses and DEPRECATED_ACTION_RE.match(uses):
                errors.append(
                    f"{name}:{job_id}:step[{idx}]: deprecated Node-20 action `{uses}`"
                )
            run_body = step.get("run")
            if isinstance(run_body, str):
                for m in UNSAFE_RUN_EXPR_RE.finditer(run_body):
                    errors.append(
                        f"{name}:{job_id}:step[{idx}]: unsafe shell expression `{m.group(0)}` in `run:` (pass via `env:`)"
                    )
            with_map = step.get("with")
            if isinstance(with_map, dict) and isinstance(with_map.get("script"), str):
                if "ssh-action" in uses:
                    for m in UNSAFE_RUN_EXPR_RE.finditer(with_map["script"]):
                        errors.append(
                            f"{name}:{job_id}:step[{idx}]: unsafe shell expression `{m.group(0)}` in SSH `script:` (pass via `env:` + `envs:`)"
                        )

    return errors


def check_directory(workflows_dir: Path = WORKFLOWS_DIR) -> list[str]:
    errors: list[str] = []
    files = sorted(list(workflows_dir.glob("*.yml")) + list(workflows_dir.glob("*.yaml")))
    if not files:
        return [f"No workflow files found in {workflows_dir}"]
    for wf in files:
        errors.extend(check_workflow_text(wf.name, wf.read_text(encoding="utf-8")))
    return errors


def main() -> int:
    errors = check_directory()
    if errors:
        sys.stderr.write("GitHub Actions workflow check failed:\n")
        for err in errors:
            sys.stderr.write(f"  - {err}\n")
        return 1
    print("check_workflows: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
