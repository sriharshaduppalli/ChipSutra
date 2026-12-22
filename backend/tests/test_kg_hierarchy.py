"""Tests for separated hierarchical design KGs and cross-cutting CRP overlay."""
from pathlib import Path

from kg_loader import (
    CROSS_CUTTING_KG_FILE,
    CROSS_LEVEL_KG_FILE,
    DESIGN_KG_FILES,
    KG_DIR,
    LANGUAGE_KG_FILE,
    kg_gates_for_level,
    load_cross_level_links,
    load_kg_file,
    load_level_kg,
    validate_cross_level_links,
    validate_kg,
)


def test_sv_uvm_language_kg_is_separate_from_design_kgs():
    assert (KG_DIR / LANGUAGE_KG_FILE).exists()
    assert LANGUAGE_KG_FILE not in DESIGN_KG_FILES.values()
    assert LANGUAGE_KG_FILE != CROSS_CUTTING_KG_FILE


def test_all_design_and_crp_kgs_pass_schema_validation():
    for level, fname in DESIGN_KG_FILES.items():
        kg = load_kg_file(fname)
        ok, errs = validate_kg(kg)
        assert ok, f"{fname} invalid: {errs}"
        assert kg["level"] == level

    crp = load_kg_file(CROSS_CUTTING_KG_FILE)
    ok, errs = validate_kg(crp)
    assert ok, f"{CROSS_CUTTING_KG_FILE} invalid: {errs}"
    assert crp["level"] == "cross_cutting"


def test_level_loader_and_crp_overlay_gates():
    ip_only = load_level_kg("ip", include_crp=False)
    assert "clock_reset_power" not in ip_only
    ip_gates = kg_gates_for_level("ip", include_crp=False)
    assert "handshake_stable" in ip_gates
    assert "supply_ramp_before_clk" not in ip_gates

    soc_with_crp = load_level_kg("soc", include_crp=True)
    assert "clock_reset_power" in soc_with_crp
    soc_gates = kg_gates_for_level("soc", include_crp=True)
    assert "power_up_seq" in soc_gates
    assert "supply_ramp_before_clk" in soc_gates
    assert "async_assert_sync_deassert" in soc_gates


def test_unknown_level_falls_back_to_block():
    bundle = load_level_kg("unknown_level")
    assert bundle["level"] == "block"
    assert bundle["primary"]["level"] == "block"


def test_cross_level_links_valid_and_complete():
    raw = load_kg_file(CROSS_LEVEL_KG_FILE)
    ok, errs = validate_cross_level_links(raw)
    assert ok, f"{CROSS_LEVEL_KG_FILE} invalid: {errs}"
    links = load_cross_level_links()
    assert len(links) == 10
    assert {l["src_level"] for l in links} == set(DESIGN_KG_FILES) | {"clock_reset_power"}
    assert LANGUAGE_KG_FILE not in {CROSS_LEVEL_KG_FILE}


def test_canonical_ids_unique_in_ip_kg():
    ip_kg = load_kg_file(DESIGN_KG_FILES["ip"])
    cids = [n["canonical_id"] for n in ip_kg["nodes"] if "canonical_id" in n]
    assert len(cids) == 20
    assert len(cids) == len(set(cids))
    assert "IP_AXI_001_HANDSHAKE" in cids
    assert "IP_I2C_001_CLOCK_STRETCH" in cids
    assert "IP_CRC_001_GENERATION" in cids


def test_ip_sva_template_refs_resolve():
    ip_kg = load_kg_file(DESIGN_KG_FILES["ip"])
    knowledge_root = KG_DIR.parent
    for n in ip_kg["nodes"]:
        ref = n.get("sva_template_ref")
        if not ref:
            continue
        fname, anchor = ref.split("#", 1)
        path = knowledge_root / fname
        assert path.exists(), f"missing SVA template file: {path}"
        assert anchor in path.read_text(encoding="utf-8"), f"missing anchor {anchor} in {fname}"



