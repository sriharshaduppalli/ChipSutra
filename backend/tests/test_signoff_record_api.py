"""API guards on the sign-off evidence record.

The important behaviour is what the API *refuses*: signing a FAIL, accepting a
waiver with no owner or a past expiry, and pretending a Verilator run is a
vendor tool of record.
"""
from __future__ import annotations

import asyncio
import os
from datetime import date, datetime, timedelta, timezone

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "chipsutra_test")

import server  # noqa: E402
from signoff_evidence import build_record  # noqa: E402

USER = {"id": "u1", "email": "dv@example.com", "name": "DV"}
PROJECT = {"id": "p1", "user_id": "u1", "collaborators": []}


class _Cursor:
    def __init__(self, docs):
        self._docs = docs

    async def to_list(self, n):
        return self._docs[:n]


class _Coll:
    def __init__(self, docs):
        self.docs = {d["id"]: dict(d) for d in docs}

    async def find_one(self, q, proj=None):
        d = self.docs.get(q.get("id"))
        return dict(d) if d else None

    async def update_one(self, q, upd):
        d = self.docs.get(q.get("id"))
        if d is not None:
            d.update((upd or {}).get("$set") or {})

    def find(self, q=None, proj=None):
        return _Cursor([])


class _DB:
    def __init__(self, gens):
        self.generations = _Coll(gens)
        self.projects = _Coll([PROJECT])
        self.users = _Coll([USER])
        self.audit_logs = _Coll([])
        self.orgs = _Coll([])


def _gen(record):
    return {"id": "g1", "project_id": "p1", "module": "testbench", "output": "module tb; endmodule",
            "learning": {"signoff_record": record} if record else {}}


def _signoff_record(**over):
    kw = dict(
        dut_name="dut", profile="signoff", claim_label="golden",
        simulator={"engine": "vcs"}, compile_ok=True, sim_pass=True,
        mutation={"kill_rate": 1.0, "total": 6}, coverage={"overall": 88.0},
        formal={"status": "pass"}, today=date.today(),
    )
    kw.update(over)
    return build_record(**kw)


@pytest.fixture()
def wire(monkeypatch):
    def _wire(record):
        db = _DB([_gen(record)])
        monkeypatch.setattr(server, "db", db)

        async def _require(pid, uid, role="viewer", *, api_key=None):
            return PROJECT

        monkeypatch.setattr(server, "require_project", _require)
        return db

    return _wire


def _run(coro):
    return asyncio.run(coro)


def test_record_endpoint_reports_missing_evidence(wire):
    wire(None)
    out = _run(server.generation_signoff_record("g1", user=USER))
    assert out["available"] is False
    assert "sim" in out["reason"].lower()


def test_record_endpoint_reports_integrity_and_signature(monkeypatch, wire):
    rec = _signoff_record()
    db = wire(rec)
    out = _run(server.generation_signoff_record("g1", user=USER))
    assert out["available"] is True
    assert out["integrity"]["record_id_matches"] is True
    assert out["signature_ok"] is False
    assert out["decision"] == "PASS"

    # Tamper with a stored record: the hash must stop matching.
    db.generations.docs["g1"]["learning"]["signoff_record"]["runs"]["sim"]["pass"] = False
    out2 = _run(server.generation_signoff_record("g1", user=USER))
    assert out2["integrity"]["record_id_matches"] is False


def test_refuses_to_sign_a_fail_record(wire):
    rec = _signoff_record(coverage=None)  # signoff profile needs coverage
    wire(rec)
    before = _run(server.generation_signoff_record("g1", user=USER))
    assert before["decision"] == "FAIL"
    with pytest.raises(server.HTTPException) as exc:
        _run(server.sign_generation_record("g1", server.SignoffSignIn(signed_by="lead@x.com"), user=USER))
    assert exc.value.status_code == 400
    assert "FAIL" in exc.value.detail


def test_sign_requires_named_person(wire):
    wire(_signoff_record())
    with pytest.raises(server.HTTPException) as exc:
        _run(server.sign_generation_record("g1", server.SignoffSignIn(signed_by="   "), user=USER))
    assert exc.value.status_code == 400
    assert "signed_by" in exc.value.detail


def test_signing_verilator_run_warns_it_is_not_vendor_signoff(wire):
    rec = _signoff_record(profile="readiness", simulator={"engine": "verilator", "version": "5.032"})
    db = wire(rec)
    # Readiness profile with verilator is CONDITIONAL, so signing is allowed…
    out = _run(server.generation_signoff_record("g1", user=USER))
    assert out["decision"] in ("CONDITIONAL_PASS", "PASS")
    # …but the signature response must say what it is not.
    signed = _run(server.sign_generation_record("g1", server.SignoffSignIn(signed_by="lead@x.com"), user=USER))
    assert signed["tool_of_record"] is False
    assert "not a vendor tapeout sign-off" in signed["warning"]
    assert db.generations.docs["g1"]["learning"]["signoff_record"]["signature"]["signed_by"] == "lead@x.com"


def test_waiver_without_owner_is_rejected(wire):
    wire(_signoff_record())
    bad = server.SignoffRestateIn(
        waivers=[server.SignoffWaiverIn(gate="g_coverage", owner="", reason="later", expires="2030-01-01")]
    )
    with pytest.raises(server.HTTPException) as exc:
        _run(server.restate_generation_waivers("g1", bad, user=USER))
    assert exc.value.status_code == 400
    assert "owner" in exc.value.detail


def test_waiver_with_past_expiry_is_rejected(wire):
    wire(_signoff_record())
    # UTC, and two days back. Using local date.today() minus one day made this
    # test fail whenever the local date was ahead of UTC (e.g. 00:11 IST), because
    # production compares against the UTC date: "yesterday local" could equal
    # "today UTC", so the waiver looked valid.
    past = (datetime.now(timezone.utc).date() - timedelta(days=2)).isoformat()
    bad = server.SignoffRestateIn(
        waivers=[server.SignoffWaiverIn(gate="g_coverage", owner="a@x.com", reason="late", expires=past)]
    )
    with pytest.raises(server.HTTPException) as exc:
        _run(server.restate_generation_waivers("g1", bad, user=USER))
    assert exc.value.status_code == 400
    assert "expired" in exc.value.detail


def test_valid_waiver_restates_fail_to_conditional_and_voids_signature(wire):
    db = wire(_signoff_record(coverage=None, waivers=[
        {"id": "W-1", "gate": "g_coverage", "owner": "lead@x.com",
         "reason": "coverage model lands with IP 2.0", "expires": "2030-01-01"}
    ]))
    out = _run(server.sign_generation_record("g1", server.SignoffSignIn(signed_by="lead@x.com"), user=USER))
    assert out["ok"] is True

    good = server.SignoffRestateIn(
        waivers=[server.SignoffWaiverIn(id="W-2", gate="g_coverage", owner="lead@x.com",
                                        reason="still pending", expires="2030-06-30")]
    )
    res = _run(server.restate_generation_waivers("g1", good, user=USER))
    assert res["decision"] == "CONDITIONAL_PASS"
    assert any("waived" in c for c in res["conditions"])
    assert db.generations.docs["g1"]["learning"]["signoff_record"]["signature"]["signed_by"] is None


def test_markdown_report_endpoint(wire):
    wire(_signoff_record())
    resp = _run(server.generation_signoff_report("g1", user=USER))
    body = resp.body.decode("utf-8")
    assert "Sign-off evidence" in body
    assert "Tool of record: yes" in body
    assert "not a vendor tapeout certificate" in body
