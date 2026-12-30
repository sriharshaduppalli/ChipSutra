"""Neutral multi-task ChipSutra-VLSI Modelfiles (v1.11.0)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MF = ROOT / "models" / "chipsutra-vlsi"


def _system(text: str) -> str:
    start = text.index('SYSTEM """') + len('SYSTEM """')
    end = text.index('"""', start)
    return text[start:end]


def test_version_is_1110():
    assert (MF / "VERSION").read_text(encoding="utf-8").strip() == "1.11.0"


def test_3b_7b_14b_have_no_baked_counter_rtl_fewshot():
    for name in ("3b", "7b", "14b"):
        text = (MF / f"Modelfile.{name}").read_text(encoding="utf-8")
        body = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
        assert "MESSAGE user" not in body, f"{name} still has baked MESSAGE user"
        assert "MESSAGE assistant" not in body, f"{name} still has baked MESSAGE assistant"
        assert "counter_rtl" not in body, f"{name} still references counter_rtl"
        sys_p = _system(body)
        assert "verification-only" in sys_p, name
        assert "Spec->RTL" in sys_p, name
        assert "Formal SVA" in sys_p, name
        assert "always #5" not in sys_p, name
        assert len(sys_p) < 1800, f"{name} SYSTEM still {len(sys_p)} chars"


def test_1_5b_and_ft_are_slim_no_rtl_preference_on_tb():
    for name in ("Modelfile.1.5b", "Modelfile.ft.example"):
        text = (MF / name).read_text(encoding="utf-8")
        sys_p = _system(text)
        assert "Prefer synthesizable RTL unless" not in sys_p
        assert "Spec→RTL" in sys_p or "Spec->RTL" in sys_p
        assert "LAYERED" in sys_p
