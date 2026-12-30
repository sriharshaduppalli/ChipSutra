"""One layered TB shape across ChipSutra-VLSI Modelfiles (v1.10.0)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MF = ROOT / "models" / "chipsutra-vlsi"

LAYERED = (
    "interface counter_rtl_if",
    "class counter_rtl_generator",
    "class counter_rtl_driver",
    "class counter_rtl_monitor",
    "class counter_rtl_scoreboard",
    "class counter_rtl_env",
    "class counter_rtl_test",
    "expected = expected + 1'b1",
    "@(negedge vif.clk)",
    "covergroup cg_counter",
)


def _system(text: str) -> str:
    start = text.index('SYSTEM """') + len('SYSTEM """')
    end = text.index('"""', start)
    return text[start:end]


def test_version_is_1110():
    assert (MF / "VERSION").read_text(encoding="utf-8").strip() == "1.11.0"


def test_3b_has_no_baked_counter_rtl_fewshot():
    text = (MF / "Modelfile.3b").read_text(encoding="utf-8")
    body = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    assert "MESSAGE user" not in body
    assert "MESSAGE assistant" not in body
    assert "counter_rtl" not in body
    sys_p = _system(body)
    assert "verification-only" in sys_p
    assert "Spec->RTL" in sys_p
    assert "Formal SVA" in sys_p
    assert len(sys_p) < 1800, f"3b SYSTEM still {len(sys_p)} chars"


def test_7b_14b_share_layered_fewshot():
    bodies = {
        name: (MF / f"Modelfile.{name}").read_text(encoding="utf-8")
        for name in ("7b", "14b")
    }
    for name, text in bodies.items():
        for needle in LAYERED:
            assert needle in text, f"{name} missing {needle}"
        sys_p = _system(text)
        assert "Prefer synthesizable RTL unless" not in sys_p
        assert "UCIe/BoW flit" not in sys_p
        assert "verification-only" in sys_p
        assert "LAYERED" in sys_p
        assert "Formal SVA" in sys_p
        assert len(sys_p) < 1800, f"{name} SYSTEM still {len(sys_p)} chars"


def test_1_5b_and_ft_are_slim_no_rtl_preference_on_tb():
    for name in ("Modelfile.1.5b", "Modelfile.ft.example"):
        text = (MF / name).read_text(encoding="utf-8")
        sys_p = _system(text)
        assert "Prefer synthesizable RTL unless" not in sys_p
        assert "Spec→RTL" in sys_p or "Spec->RTL" in sys_p
        assert "LAYERED" in sys_p
