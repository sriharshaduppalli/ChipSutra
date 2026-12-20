"""CI guard: ChipSutra code, prompts, knowledge and docs must not name the third-party projects,
tutorials or books it learned from. Learn the idea, write it in ChipSutra's own words.

Tools ChipSutra actually runs or imports (Verilator, Yosys, Questa, OpenTitan hjson, ...) are
interoperability names and are not listed here.
"""
from __future__ import annotations

import codecs
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, Iterable, List

ROOT = Path(__file__).resolve().parent.parent

# ROT13 so this guard does not itself carry the names it forbids.
_ENCODED = (
    "nfsvtb", "puvcirevsl", r"ora\f*pbura", "snfg-genpx\\f+fin",
    "finyvag", "spbiyvag", "sctnyvag", "fipx", "clfyvag", "lblbyvag", "viy_hiz",
)
FORBIDDEN = re.compile(
    r"\b(?:" + "|".join(codecs.decode(n, "rot13") for n in _ENCODED) + r")\b",
    re.I,
)

SKIP_FILES = {"scripts/check_external_names.py"}
SKIP_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".woff", ".woff2", ".ttf", ".pdf", ".zip", ".gz")
MAX_BYTES = 2_000_000


def tracked_files() -> List[str]:
    res = subprocess.run(["git", "ls-files"], cwd=str(ROOT), capture_output=True, text=True, check=True)
    return [line.strip().replace("\\", "/") for line in res.stdout.splitlines() if line.strip()]


def _read(path: str) -> str:
    p = ROOT / path
    if not p.is_file() or p.stat().st_size > MAX_BYTES:
        return ""
    return p.read_bytes().decode("utf-8", errors="ignore")


def find_violations(paths: Iterable[str], read: Callable[[str], str] = _read) -> List[str]:
    bad: List[str] = []
    for path in paths:
        if path in SKIP_FILES or path.lower().endswith(SKIP_SUFFIXES):
            continue
        for n, line in enumerate(read(path).splitlines(), 1):
            m = FORBIDDEN.search(line)
            if m:
                bad.append(f"{path}:{n}: {m.group(0)}")
    return bad


def main() -> int:
    bad = find_violations(tracked_files())
    if bad:
        sys.stderr.write("Third-party source names found (rewrite in ChipSutra's own words):\n")
        for item in bad[:50]:
            sys.stderr.write(f"  - {item}\n")
        return 1
    print("check_external_names: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
