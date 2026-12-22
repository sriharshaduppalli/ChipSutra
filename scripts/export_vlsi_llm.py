"""Export the canonical ChipSutra-VLSI model files into the public LLM repo.

Direction
---------
ChipSutra is canonical: the model work (slim SYSTEM, one layered TB shape, num_ctx 4096,
repeat_penalty 1.05, baked few-shot) lives in `models/chipsutra-vlsi/`, and
ChipSutra-VLSI-LLM is a published mirror. This script exports ChipSutra -> repo, and
`--check` fails when the two drift. `.github/workflows/sync-vlsi-modelfiles.yml` runs
`--check` only; it never writes to either repo.

Usage
-----
  python scripts/export_vlsi_llm.py --repo ../ChipSutra-VLSI-LLM
  python scripts/export_vlsi_llm.py --repo ../ChipSutra-VLSI-LLM --check
  python scripts/export_vlsi_llm.py --repo ../ChipSutra-VLSI-LLM --dry-run
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path
from typing import Dict, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from toolchain import ROOT, load as load_toolchain, modelfile_base  # noqa: E402

_TC = load_toolchain()
MODELS = ROOT / _TC["paths"]["modelfiles"]
KNOWLEDGE = ROOT / _TC["paths"]["knowledge"]

# The repo keeps its historical layout so existing links and scripts keep working.
MIRROR_MODELFILE_DIR = "modelfiles"
MIRROR_ENV = "toolchain.env"
# RAG prompt files the app retrieves. Four are shared with the repo's prompts/.
RAG_MAP = {
    "vlsi_protocols_compact.txt": "prompts/vlsi_protocols_compact.txt",
    "vlsi_soc_dft_power.txt": "prompts/vlsi_soc_dft_power.txt",
    "vlsi_verification_glossary.txt": "prompts/vlsi_verification_glossary.txt",
    "vlsi_formal_and_signoff.txt": "prompts/vlsi_formal_and_signoff.txt",
    "covergroup_patterns.txt": "prompts/covergroup_patterns.txt",
    "block_arithmetic_patterns.txt": "prompts/block_arithmetic_patterns.txt",
    "ip_protocol_patterns.txt": "prompts/ip_protocol_patterns.txt",
    "ip_extended_patterns.txt": "prompts/ip_extended_patterns.txt",
    "ip_sva_templates.txt": "prompts/ip_sva_templates.txt",
    "subsystem_integration_patterns.txt": "prompts/subsystem_integration_patterns.txt",
    "soc_system_patterns.txt": "prompts/soc_system_patterns.txt",
    "chiplet_patterns.txt": "prompts/chiplet_patterns.txt",
    "interchiplet_patterns.txt": "prompts/interchiplet_patterns.txt",
    "clock_reset_power_patterns.txt": "prompts/clock_reset_power_patterns.txt",
}
# Subdirectories mirrored verbatim (separated KGs + Verilator-linted SVA checkers).
DIR_MAP = {
    "kg": ("knowledge/kg", "kg_*.json"),
    "sva": ("verification/sva", "*.sv"),
}
DOC_MAP = {
    # LORA.md is deliberately NOT mapped onto the repo's docs/FINE_TUNING.md:
    # they serve different audiences. FINE_TUNING.md explains standalone
    # fine-tuning to a repo user; LORA.md documents ChipSutra's internal loop and
    # references scripts that do not exist in the repo. Overwriting would give
    # repo users commands that fail.
    "COMPETITIVE.md": "docs/COMPETITIVE.md",
}

# One output = (label, path inside the mirror, exact bytes the mirror must hold).
Output = Tuple[str, Path, bytes]


def modelfiles() -> List[Path]:
    """Every buildable Modelfile (`Modelfile.<tag>`); `*.example` templates are not published."""
    return sorted(p for p in MODELS.glob("Modelfile.*") if p.is_file() and not p.name.endswith(".example"))


def mirror_env(tc: dict = _TC) -> str:
    """The mirror's `toolchain.env`: the subset of toolchain.json its scripts need."""
    name, default_tag = tc["models"]["fast"].split(":", 1)
    rows = [
        ("CHIPSUTRA_VLSI_MODEL", name),
        ("CHIPSUTRA_VLSI_DEFAULT_TAG", default_tag),
        ("OLLAMA_URL", f"http://localhost:{tc['ports']['ollama']}"),
        ("OLLAMA_DOWNLOAD_URL", tc["ollama"]["download_url"]),
        ("OLLAMA_WINGET_ID", tc["ollama"]["winget_id"]),
        ("CHIPSUTRA_PYTHON_VERSION", tc["runtime"]["python"]),
    ]
    head = [
        "# Generated from ChipSutra toolchain.json by scripts/export_vlsi_llm.py. Do not edit here.",
        "# An environment variable with the same name overrides any value.",
        "# Model tags and base images come from modelfiles/Modelfile.<tag> (the FROM line).",
    ]
    return "\n".join(head + [f"{k}={v}" for k, v in rows]) + "\n"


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

    for p in modelfiles():
        name = p.name
        if not modelfile_base(p):
            problems.append(f"{name} has no FROM line")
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


def outputs() -> List[Output]:
    """Every file the mirror must hold, with its exact content."""
    out: List[Output] = []
    for src in modelfiles():
        out.append((f"model {src.name}", Path(MIRROR_MODELFILE_DIR) / src.name, src.read_bytes()))
    for src_name, dst_rel in RAG_MAP.items():
        src = KNOWLEDGE / src_name
        if src.is_file():
            out.append((f"rag {src_name}", Path(dst_rel), src.read_bytes()))
    for src_sub, (dst_sub, pattern) in DIR_MAP.items():
        sub_dir = KNOWLEDGE / src_sub
        if sub_dir.is_dir():
            for src in sorted(sub_dir.glob(pattern)):
                if src.is_file():
                    out.append((f"{src_sub} {src.name}", Path(dst_sub) / src.name, src.read_bytes()))
    for src_name, dst_rel in DOC_MAP.items():
        src = MODELS / src_name
        if src.is_file():
            out.append((f"doc {src_name}", Path(dst_rel), src.read_bytes()))
    ver = MODELS / "VERSION"
    if ver.is_file():
        out.append(("VERSION", Path("VERSION"), ver.read_bytes()))
    out.append(("env toolchain.env", Path(MIRROR_ENV), mirror_env().encode("utf-8")))
    return out


def _digest(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def compare(repo: Path) -> Dict[str, List[Tuple[str, str]]]:
    """Classify every mirrored file as same / differs / missing_in_repo / stale_in_repo."""
    result: Dict[str, List[Tuple[str, str]]] = {"same": [], "differs": [], "missing_in_repo": [], "stale_in_repo": []}
    for label, dst_rel, data in outputs():
        dst = repo / dst_rel
        if not dst.is_file():
            result["missing_in_repo"].append((label, dst_rel.as_posix()))
            continue
        same = _digest(dst.read_bytes()) == _digest(data)
        result["same" if same else "differs"].append((label, dst_rel.as_posix()))
    published = {p.name for p in modelfiles()}
    for extra in sorted((repo / MIRROR_MODELFILE_DIR).glob("Modelfile.*")):
        if extra.name not in published:
            result["stale_in_repo"].append((f"model {extra.name}", f"{MIRROR_MODELFILE_DIR}/{extra.name}"))
    return result


def report(rep: Dict[str, List[Tuple[str, str]]]) -> bool:
    drift = rep["differs"] + rep["missing_in_repo"] + rep["stale_in_repo"]
    for label, rel in rep["same"]:
        print(f"  ok        {label:<28} {rel}")
    for label, rel in rep["differs"]:
        print(f"  DRIFT     {label:<28} {rel}")
    for label, rel in rep["missing_in_repo"]:
        print(f"  MISSING   {label:<28} {rel}  (not in repo)")
    for label, rel in rep["stale_in_repo"]:
        print(f"  STALE     {label:<28} {rel}  (no longer published; delete it)")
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
            print(f"in sync - repo matches {MODELS.relative_to(ROOT).as_posix()}")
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
    for label, dst_rel, data in outputs():
        dst = repo / dst_rel
        if dst.is_file() and _digest(dst.read_bytes()) == _digest(data):
            continue
        if not args.dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        print(f"  {verb} {label:<28} -> {dst_rel.as_posix()}")
    for label, rel in rep["stale_in_repo"]:
        if not args.dry_run:
            (repo / rel).unlink()
        print(f"  {'would delete' if args.dry_run else 'deleted'} {label:<25} {rel}")

    if not args.dry_run:
        print()
        version = (MODELS / "VERSION").read_text().strip()
        print(f"VERSION in repo is now {version}")
        print(f"Next: review the diff, then commit and tag v{version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
