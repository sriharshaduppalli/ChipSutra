"""Generate or drift-check `docs/RULES.md` from `backend/rules`."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from rules.registry import render_rules_markdown  # noqa: E402

OUT_PATH = ROOT / "docs" / "RULES.md"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="Exit non-zero if docs/RULES.md is stale")
    args = ap.parse_args()

    expected = render_rules_markdown()
    if args.check:
        if not OUT_PATH.is_file():
            sys.stderr.write("docs/RULES.md is missing. Run: python scripts/gen_rules_doc.py\n")
            return 1
        actual = OUT_PATH.read_text(encoding="utf-8")
        if actual != expected:
            sys.stderr.write("docs/RULES.md is out of date. Run: python scripts/gen_rules_doc.py\n")
            return 1
        print("gen_rules_doc: OK")
        return 0

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(expected, encoding="utf-8", newline="\n")
    print(f"Wrote {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
