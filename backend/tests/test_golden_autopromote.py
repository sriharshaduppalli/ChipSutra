"""Tests for enterprise-safe 3-lane golden auto-promotion, admin curation, and digest."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tb_promote as tp


_CUSTOM_RTL = """module my_widget (
  input  logic       clk,
  input  logic       rst_n,
  input  logic [3:0] cmd,
  input  logic       kick,
  output logic [3:0] tag,
  output logic       alert
);
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      tag <= 4'd0;
      alert <= 1'b0;
    end else if (kick) begin
      tag <= cmd;
      alert <= (cmd == 4'hF);
    end
  end
endmodule
"""

_CUSTOM_TB = """module my_widget_tb;
  my_widget dut();
  // promoted tb placeholder v1
endmodule
"""

_CUSTOM_TB_V2 = """module my_widget_tb;
  my_widget dut();
  // promoted tb placeholder v2
endmodule
"""


def _use_tmp_learning(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(tp, "learning_dir", lambda: tmp_path)
    monkeypatch.setenv("CHIPSUTRA_PUBLIC_MODE", "true")


def test_auto_promote_rejects_unproven_or_partial_mutants(monkeypatch, tmp_path):
    _use_tmp_learning(monkeypatch, tmp_path)

    r1 = tp.auto_promote_verified(
        rtl=_CUSTOM_RTL,
        tb_sv=_CUSTOM_TB,
        verdict="sim_pass_unproven",
        mutation={"killed": 2, "total": 2, "kill_rate": 1.0},
        tenant="org_a",
    )
    assert not r1["ok"] and r1["reason"] == "verdict_not_verified_oss"

    r2 = tp.auto_promote_verified(
        rtl=_CUSTOM_RTL,
        tb_sv=_CUSTOM_TB,
        verdict="verified_oss",
        mutation={"killed": 1, "total": 2, "kill_rate": 0.5},
        tenant="org_a",
    )
    assert not r2["ok"] and r2["reason"] == "insufficient_mutant_kill"

    r3 = tp.auto_promote_verified(
        rtl=_CUSTOM_RTL,
        tb_sv=_CUSTOM_TB,
        verdict="verified_oss",
        mutation={"killed": 1, "total": 1, "kill_rate": 1.0},
        tenant="org_a",
        min_mutants=2,
    )
    assert not r3["ok"] and r3["reason"] == "insufficient_mutant_kill"

    r4 = tp.auto_promote_verified(
        rtl=_CUSTOM_RTL,
        tb_sv=_CUSTOM_TB,
        verdict="verified_oss",
        mutation={"killed": 2, "total": 2, "kill_rate": 1.0},
        tenant="",
    )
    assert not r4["ok"] and r4["reason"] == "missing_tenant"


def test_auto_promote_versioning_isolation_and_revocation(monkeypatch, tmp_path):
    _use_tmp_learning(monkeypatch, tmp_path)

    r1 = tp.auto_promote_verified(
        rtl=_CUSTOM_RTL,
        tb_sv=_CUSTOM_TB,
        verdict="verified_oss",
        mutation={"killed": 3, "total": 3, "kill_rate": 1.0, "mutants": [{"mutant": "drop_reset", "status": "killed"}]},
        dut_name="my_widget",
        tenant="org_a",
        promoted_by="alice@example.com",
    )
    assert r1["ok"] and r1["version"] == 1 and r1["supersedes_id"] is None

    # Tenant isolation: org_b cannot see org_a's golden
    mod = {
        "name": "other_widget",
        "ports": [
            {"name": "clk", "direction": "input", "bits": 1},
            {"name": "rst_n", "direction": "input", "bits": 1},
            {"name": "cmd", "direction": "input", "bits": 4},
            {"name": "kick", "direction": "input", "bits": 1},
            {"name": "tag", "direction": "output", "bits": 4},
            {"name": "alert", "direction": "output", "bits": 1},
        ],
    }
    tp.set_tenant("org_b")
    assert tp.try_render_promoted(mod) is None

    # org_a sees v1 with module name rewritten
    tp.set_tenant("org_a")
    sv1 = tp.try_render_promoted(mod)
    assert sv1 is not None and "v1" in sv1 and "other_widget" in sv1

    # Promote v2 -> supersedes v1
    r2 = tp.auto_promote_verified(
        rtl=_CUSTOM_RTL,
        tb_sv=_CUSTOM_TB_V2,
        verdict="verified_oss",
        mutation={"killed": 4, "total": 4, "kill_rate": 1.0},
        dut_name="my_widget",
        tenant="org_a",
        promoted_by="bob@example.com",
    )
    assert r2["ok"] and r2["version"] == 2 and r2["supersedes_id"] == r1["id"]
    active = tp.list_promoted_goldens(tenant="org_a")
    assert len(active) == 1 and active[0]["id"] == r2["id"] and active[0]["version"] == 2

    all_rows = tp.list_promoted_goldens(tenant="org_a", include_inactive=True)
    assert len(all_rows) == 2

    # Admin revokes v2 -> immediately removed from active lookup
    rev = tp.admin_revoke_golden(r2["id"], revoked_by="admin@example.com", reason="bad edge case")
    assert rev["ok"] and rev["reason"] == "revoked"
    assert tp.list_promoted_goldens(tenant="org_a") == []
    assert tp.try_render_promoted(mod) is None

    # Double revoke reports already_revoked
    rev2 = tp.admin_revoke_golden(r2["id"], revoked_by="admin@example.com")
    assert not rev2["ok"] and rev2["reason"] == "already_revoked"


def test_golden_learning_digest_aggregates_goldens_and_failfix(monkeypatch, tmp_path):
    _use_tmp_learning(monkeypatch, tmp_path)

    ff = tmp_path / "failfix.jsonl"
    monkeypatch.setattr("failfix_log.failfix_path", lambda: ff)
    ff.write_text(
        "\n".join([
            json.dumps({"error_codes": ["BLKANDNBLK"], "verified": True}),
            json.dumps({"error_codes": ["BLKANDNBLK", "WIDTHTRUNC"], "verified": False}),
        ])
        + "\n",
        encoding="utf-8",
    )

    tp.auto_promote_verified(
        rtl=_CUSTOM_RTL,
        tb_sv=_CUSTOM_TB,
        verdict="verified_oss",
        mutation={"killed": 2, "total": 2, "kill_rate": 1.0},
        tenant="org_a",
    )

    digest = tp.golden_learning_digest(min_count=1)
    assert digest["active_promoted_count"] == 1
    assert digest["by_source"]["auto_agent_run"] == 1
    clusters = {c["error_code"]: c for c in digest["failfix_clusters"]}
    assert clusters["BLKANDNBLK"] == {"error_code": "BLKANDNBLK", "total": 2, "verified_fixes": 1}
    assert clusters["WIDTHTRUNC"] == {"error_code": "WIDTHTRUNC", "total": 1, "verified_fixes": 0}
