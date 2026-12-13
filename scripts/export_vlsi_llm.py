"""Export the canonical ChipSutra-VLSI model files into the public LLM repo.

Why the direction is inverted
-----------------------------
`docs/LLM_SYNC.md` and `.github/workflows/sync-vlsi-modelfiles.yml` both assume
ChipSutra-VLSI-LLM is canonical and copy repo -> ChipSutra. Reality diverged:
the architecture work (slim SYSTEM, one layered TB shape, num_ctx 4096,
repeat_penalty 1.05, baked few-shot) happened in `models/chipsutra-vlsi/` and is
now at v1.8.1, while the repo is still v1.2.1. Running the old sync would have
regressed the product, including back to `repeat_penalty 1.18` — a known defect
that punished repeated port names.

So ChipSutra is canonical and the repo is a published mirror. This script
exports ChipSutra -> repo, and `--check` fails when the two drift.

Usage
-----
  python scripts/export_vlsi_llm.py --repo ../ChipSutra-VLSI-LLM
  python scripts/export_vlsi_llm.py --repo ../ChipSutra-VLSI-LLM --check
  python scripts/export_vlsi_llm.py --repo ../ChipSutra-VLSI-LLM --dry-run
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models" / "chipsutra-vlsi"
KNOWLEDGE = ROOT / "backend" / "knowledge"

# ChipSutra file -> repo file. The repo keeps its historical layout so existing
# links and scripts keep working.
MODELFILE_MAP = {
    "Modelfile.1.5b": "modelfiles/Modelfile.1.5b",
    "Modelfile.3b": "modelfiles/Modelfile.3b",
    "Modelfile.7b": "modelfiles/Modelfile.7b",
    "Modelfile.14b": "modelfiles/Modelfile.14b",
}
# RAG prompt files the app retrieves. Four are shared with the repo's prompts/.
RAG_MAP = {
    "vlsi_protocols_compact.txt": "prompts/vlsi_protocols_compact.txt",
    "vlsi_soc_dft_power.txt": "prompts/vlsi_soc_dft_power.txt",
    "vlsi_verification_glossary.txt": "prompts/vlsi_verification_glossary.txt",
    "covergroup_patterns.txt": "prompts/covergroup_patterns.txt",
}
DOC_MAP = {
    # LORA.md is deliberately NOT mapped onto the repo's docs/FINE_TUNING.md:
    # they serve different audiences. FINE_TUNING.md explains standalone
    # fine-tuning to a repo user; LORA.md documents ChipSutra's internal loop and
    # references scripts that do not exist in the repo. Overwriting would give
    # repo users commands that fail.
    "COMPETITIVE.md": "docs/COMPETITIVE.md",
}


def version_drift() -> List[str]:
    """Check the canonical files agree with VERSION.

    This is the exact drift that made the mirror untrustworthy: the VERSION file
    said 1.2.6 while the four Modelfiles claimed 1.2.2, 1.2.3 and 1.2.7. Nobody
    could tell which was current, so the public repo shipped a different model
    than the product ran.
    """
    problems: List[str] = []
    ver_file = MODELS / "VERSION"
    if not ver_file.is_file():
        return [f"missing {ver_file}"]
    want = ver_file.read_text().strip()
    if not want:
        return ["VERSION file is empty"]

    for name in MODELFILE_MAP:
        p = MODELS / name
        if not p.is_file():
            continue
        first = p.read_text(encoding="utf-8", errors="ignore").splitlines()[:1]
        header = first[0] if first else ""
        if f"v{want}" not in header:
            problems.append(f"{name} header does not mention v{want}: {header[:80]!r}")

    # The repo doc should agree too, when present.
    card = MODELS / "learning" / "MODEL_CARD.md"
    if card.is_file():
        text = card.read_text(encoding="utf-8", errors="ignore")
        if f"`{want}`" not in text and f"v{want}" not in text:
            problems.append(f"learning/MODEL_CARD.md does not mention {want}")

    return problems


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def pairs() -> List[Tuple[Path, Path, str]]:
    """(source, destination, label) for every file that should mirror."""
    out: List[Tuple[Path, Path, str]] = []
    for src_name, dst_rel in MODELFILE_MAP.items():
        src = MODELS / src_name
        if src.is_file():
            out.append((src, Path(dst_rel), f"model {src_name}"))
    for src_name, dst_rel in RAG_MAP.items():
        src = KNOWLEDGE / src_name
        if src.is_file():
            out.append((src, Path(dst_rel), f"rag {src_name}"))
    for src_name, dst_rel in DOC_MAP.items():
        src = MODELS / src_name
        if src.is_file():
            out.append((src, Path(dst_rel), f"doc {src_name}"))
    ver = MODELS / "VERSION"
    if ver.is_file():
        out.append((ver, Path("VERSION"), "VERSION"))
    return out


def compare(repo: Path) -> Dict[str, List[Tuple[str, str]]]:
    """Classify every mirrored file as same / differs / missing_in_repo / missing_in_source."""
    result: Dict[str, List[Tuple[str, str]]] = {
        "same": [], "differs": [], "missing_in_repo": [], "missing_in_source": [],
    }
    for src, dst_rel, label in pairs():
        dst = repo / dst_rel
        if not src.is_file():
            result["missing_in_source"].append((label, str(dst_rel)))
            continue
        if not dst.is_file():
            result["missing_in_repo"].append((label, str(dst_rel)))
            continue
        (result["same"] if sha(src) == sha(dst) else result["differs"]).append(
            (label, str(dst_rel))
        )
    return result


def report(rep: Dict[str, List[Tuple[str, str]]]) -> bool:
    drift = rep["differs"] + rep["missing_in_repo"]
    for label, rel in rep["same"]:
        print(f"  ok        {label:<28} {rel}")
    for label, rel in rep["differs"]:
        print(f"  DRIFT     {label:<28} {rel}")
    for label, rel in rep["missing_in_repo"]:
        print(f"  MISSING   {label:<28} {rel}  (not in repo)")
    for label, rel in rep["missing_in_source"]:
        print(f"  skipped   {label:<28} {rel}  (no source file)")
    return not drift


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True, help="path to the ChipSutra-VLSI-LLM checkout")
    ap.add_argument("--check", action="store_true", help="report drift, do not write (CI)")
    ap.add_argument("--dry-run", action="store_true", help="show what would change")
    args = ap.parse_args()

    repo = Path(args.repo).resolve()
    if not (repo / ".git").exists():
        print(f"error: {repo} is not a git checkout", file=sys.stderr)
        return 2
    if not MODELS.is_dir():
        print(f"error: canonical model dir not found: {MODELS}", file=sys.stderr)
        return 2

    rep = compare(repo)
    in_sync = report(rep)

    # Internal consistency of the canonical files themselves. A mirror can match
    # perfectly while both copies lie about their version, which is what happened
    # before: VERSION said 1.2.6, Modelfiles said 1.2.2/1.2.3/1.2.7.
    vdrift = version_drift()
    print()
    if vdrift:
        print("VERSION CONSISTENCY:")
        for p in vdrift:
            print(f"  BAD  {p}")
    else:
        print("VERSION CONSISTENCY: ok (Modelfiles and VERSION agree)")

    if args.check:
        print()
        if in_sync and not vdrift:
            print("in sync - repo matches models/chipsutra-vlsi")
            return 0
        if not in_sync:
            print("DRIFT: repo is out of date. Run without --check to export.")
        if vdrift:
            print("VERSION DRIFT: fix the Modelfile headers / VERSION before exporting.")
        return 1

    if vdrift:
        print("\nrefusing to export while the canonical files disagree on VERSION.")
        print("Fix the headers above, then re-run.")
        return 1

    if in_sync:
        print("\nalready in sync - nothing to do")
        return 0

    verb = "would write" if args.dry_run else "wrote"
    for src, dst_rel, label in pairs():
        dst = repo / dst_rel
        if dst.is_file() and sha(src) == sha(dst):
            continue
        if not args.dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        print(f"  {verb} {label:<28} -> {dst_rel}")

    if not args.dry_run:
        print()
        version = (MODELS / "VERSION").read_text().strip()
        print(f"VERSION in repo is now {version}")
        print(f"Next: review the diff, then commit and tag v{version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
