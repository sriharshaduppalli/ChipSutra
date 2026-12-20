"""Relative links in tracked Markdown must point at files that exist."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
SKIP = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|#)", re.I)


def _tracked_markdown() -> list[str]:
    res = subprocess.run(["git", "ls-files", "*.md"], cwd=str(ROOT), capture_output=True, text=True, check=True)
    return [p for p in res.stdout.splitlines() if p.strip() and p != "CHANGELOG.md"]


@pytest.mark.skipif(not shutil.which("git") or not (ROOT / ".git").exists(), reason="needs a git checkout")
def test_relative_markdown_links_resolve():
    broken = []
    for md in _tracked_markdown():
        path = ROOT / md
        text = path.read_text(encoding="utf-8", errors="ignore")
        text = re.sub(r"```.*?```", "", text, flags=re.S)
        for target in LINK.findall(text):
            if SKIP.match(target):
                continue
            rel = target.split("#", 1)[0]
            if not rel:
                continue
            resolved = (path.parent / rel).resolve()
            if not resolved.is_relative_to(ROOT.resolve()) or not resolved.exists():
                broken.append(f"{md} -> {target}")
    assert broken == []
