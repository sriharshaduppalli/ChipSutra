"""Apply standard enterprise GitHub settings & labels to ChipSutra or related repos.

Idempotent and non-destructive. Uses the authenticated `gh` CLI.

Examples:
    python scripts/apply_github_repo_standards.py --repo sriharshaduppalli/ChipSutra
    python scripts/apply_github_repo_standards.py --repo sriharshaduppalli/ChipSutra-VLSI-LLM --dry-run
    python scripts/apply_github_repo_standards.py --repo sriharshaduppalli/UVM_TB_AUTOGEN
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys

STANDARD_LABELS: list[tuple[str, str, str]] = [
    ("dv-engine", "0052cc", "Verification engine: SV, UVM, SVA, formal, coverage, claims"),
    ("backend", "1d76db", "FastAPI backend, MongoDB, storage and APIs"),
    ("frontend", "5319e7", "React portal UI and waveform/coverage views"),
    ("site", "0e8a16", "Public marketing site and GitHub Pages build"),
    ("models", "fbca04", "ChipSutra-VLSI Modelfiles, prompts, RAG and learning loop"),
    ("security", "b60205", "Security hardening, auth, tenancy, sandboxing and secrets"),
    ("infra", "006b75", "Docker, CI/CD workflows, deploy and self-host tooling"),
    ("docs", "0075ca", "Documentation, guides and architecture specs"),
    ("incident", "d93f0b", "Automated production uptime or health incident"),
    ("triage", "ededed", "Needs maintainer review and area assignment"),
    ("skip-changelog", "cfd3d7", "Exclude PR from generated release notes"),
]


def _gh(args: list[str], *, dry_run: bool = False, input_json: dict | None = None) -> subprocess.CompletedProcess:
    cmd = ["gh", *args]
    if dry_run:
        print("[dry-run]", " ".join(cmd))
        if input_json is not None:
            print("         payload:", json.dumps(input_json))
        return subprocess.CompletedProcess(cmd, 0, "{}", "")
    payload = json.dumps(input_json) if input_json is not None else None
    return subprocess.run(cmd, input=payload, text=True, capture_output=True, check=False)


def apply_standards(repo: str, *, strict_checks: list[str] | None = None, dry_run: bool = False) -> int:
    print(f"==> Applying repository standards to {repo}")

    # 1. Core merge & hygiene flags
    r = _gh(
        [
            "api", "-X", "PATCH", f"repos/{repo}",
            "-F", "delete_branch_on_merge=true",
            "-F", "allow_auto_merge=true",
            "-F", "has_discussions=true",
        ],
        dry_run=dry_run,
    )
    if r.returncode != 0:
        sys.stderr.write(f"WARN: repo PATCH returned {r.returncode}: {r.stderr.strip()}\n")

    # 2. Private vulnerability reporting (GitHub Security Advisories)
    r = _gh(["api", "-X", "PUT", f"repos/{repo}/private-vulnerability-reporting"], dry_run=dry_run)
    if r.returncode != 0:
        sys.stderr.write(f"WARN: private-vulnerability-reporting returned {r.returncode}: {r.stderr.strip()}\n")

    # 3. Dependabot vulnerability alerts + automated security fixes
    r = _gh(["api", "-X", "PUT", f"repos/{repo}/vulnerability-alerts"], dry_run=dry_run)
    if r.returncode != 0:
        sys.stderr.write(f"WARN: vulnerability-alerts returned {r.returncode}: {r.stderr.strip()}\n")
    r = _gh(["api", "-X", "PUT", f"repos/{repo}/automated-security-fixes"], dry_run=dry_run)
    if r.returncode != 0:
        sys.stderr.write(f"WARN: automated-security-fixes returned {r.returncode}: {r.stderr.strip()}\n")

    # 4. Default GitHub Actions token permissions: read-only
    r = _gh(
        [
            "api", "-X", "PUT", f"repos/{repo}/actions/permissions/workflow",
            "-f", "default_workflow_permissions=read",
            "-F", "can_approve_pull_request_reviews=false",
        ],
        dry_run=dry_run,
    )
    if r.returncode != 0:
        sys.stderr.write(f"WARN: workflow permissions returned {r.returncode}: {r.stderr.strip()}\n")

    # 5. Standard subsystem & release-note labels
    for name, color, desc in STANDARD_LABELS:
        _gh(
            [
                "label", "create", name,
                "--repo", repo,
                "--color", color,
                "--description", desc,
                "--force",
            ],
            dry_run=dry_run,
        )

    # 6. Optional branch protection with strict up-to-date status checks
    if strict_checks is not None:
        info = subprocess.run(
            ["gh", "api", f"repos/{repo}", "--jq", ".default_branch"],
            text=True, capture_output=True, check=True,
        )
        default_branch = info.stdout.strip() or "main"
        body = {
            "required_status_checks": {
                "strict": True,
                "contexts": strict_checks,
            },
            "enforce_admins": True,
            "required_pull_request_reviews": {
                "dismiss_stale_reviews": True,
                "require_code_owner_reviews": False,
                "required_approving_review_count": 0,
            },
            "restrictions": None,
            "required_linear_history": False,
            "allow_force_pushes": False,
            "allow_deletions": False,
            "required_conversation_resolution": True,
        }
        r = _gh(
            ["api", "-X", "PUT", f"repos/{repo}/branches/{default_branch}/protection", "--input", "-"],
            dry_run=dry_run,
            input_json=body,
        )
        if r.returncode != 0:
            sys.stderr.write(f"WARN: branch protection returned {r.returncode}: {r.stderr.strip()}\n")

    print(f"==> Done ({repo})")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True, help="owner/repo, e.g. sriharshaduppalli/ChipSutra")
    ap.add_argument(
        "--required-check",
        action="append",
        dest="checks",
        help="Required status check context on default branch (repeatable)",
    )
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    return apply_standards(args.repo, strict_checks=args.checks, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
