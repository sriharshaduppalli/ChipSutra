"""The project sign-off endpoints must speak from the evidence records.

Prior behaviour: `/projects/{pid}/signoff` returned only the soft board, and
`/projects/{pid}/signoff.zip` shipped that board plus the old community evidence
pack — omitting the hash-stamped record, i.e. the only auditable artifact.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import zipfile
from datetime import date

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "chipsutra_test")

import server  # noqa: E402
from signoff_evidence import build_record, sign_record  # noqa: E402

USER = {"id": "u1", "email": "dv@example.com", "name": "DV"}
PROJECT = {"id": "p1", "user_id": "u1", "collaborators": []}


class _Cursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, *_a, **_k):
        return self

    async def to_list(self, n):
        return self._docs[:n]


class _Coll:
    def __init__(self, docs=None):
        self.docs = {d["id"]: dict(d) for d in (docs or [])}

    async def find_one(self, q, proj=None, sort=None):
        d = self.docs.get((q or {}).get("id"))
        return dict(d) if d else None

    def find(self, q=None, proj=None):
        return _Cursor(list(self.docs.values()))


class _DB:
    def __init__(self, gens):
        self.generations = _Coll(gens)
        self.projects = _Coll([PROJECT])
        self.users = _Coll([USER])
        for name in ("coverage_runs", "cdc_runs", "formal_runs", "simulations",
                     "synth_runs", "sta_runs"):
            setattr(self, name, _Coll([]))


def _record(dut="counter_en", *, signed=True, engine="verilator"):
    r = build_record(
        dut_name=dut,
        profile="readiness",
        claim_label="golden",
        simulator={"engine": engine, "version": "5.032"},
        compile_ok=True,
        sim_pass=True,
        seeds=[1],
        mutation={"kill_rate": 1.0, "total": 6},
        coverage={"overall": 98.1, "source": "coverage.dat"},
        formal={"status": "pass"},
        today=date.today(),
    )
    return sign_record(r, signed_by="lead@x.com") if signed else r


def _gen(gen_id, record=None, output="module tb; endmodule"):
    return {
        "id": gen_id,
        "project_id": "p1",
        "module": "testbench",
        "output": output,
        "status": "done",
        "learning": {"signoff_record": record} if record else {},
    }


@pytest.fixture()
def wire(monkeypatch):
    def _wire(gens):
        monkeypatch.setattr(server, "db", _DB(gens))

        async def _require(pid, uid, role="viewer", *, api_key=None):
            return PROJECT

        monkeypatch.setattr(server, "require_project", _require)

    return _wire


def _run(coro):
    return asyncio.run(coro)


def test_project_signoff_reports_verdict_not_just_a_board(wire):
    wire([_gen("g1", _record())])
    out = _run(server.project_signoff("p1", user=USER))
    assert out["status"] in ("CONDITIONAL_PASS", "PASS")
    assert out["design_count"] == 1
    assert out["designs"][0]["design"] == "counter_en"
    assert out["not_vendor_signoff"] is True
    # The board is still attached, but as supporting evidence.
    assert "board" in out
    assert out["readiness_score"] is not None


def test_project_signoff_with_no_records_says_so(wire):
    wire([_gen("g1", None)])
    out = _run(server.project_signoff("p1", user=USER))
    assert out["status"] == "NO_EVIDENCE"
    assert out["blockers"]


def test_zip_contains_the_hash_stamped_record(wire):
    """The download must include the auditable artifact, not just the board."""
    rec = _record()
    wire([_gen("g1", rec)])
    resp = _run(server.project_signoff_zip("p1", user=USER))
    zf = zipfile.ZipFile(io.BytesIO(resp.body))
    names = zf.namelist()
    assert "signoff.json" in names
    assert "signoff_report.md" in names
    assert any(n.startswith("records/") and n.endswith(".json") for n in names), names

    verdict = json.loads(zf.read("signoff.json"))
    assert verdict["design_count"] == 1

    embedded = json.loads(zf.read([n for n in names if n.startswith("records/") and n.endswith(".json")][0]))
    assert embedded["record_id"] == rec["record_id"]
    assert embedded["gates"]


def test_zip_without_records_still_explains_itself(wire):
    wire([_gen("g1", None)])
    resp = _run(server.project_signoff_zip("p1", user=USER))
    zf = zipfile.ZipFile(io.BytesIO(resp.body))
    report = zf.read("signoff_report.md").decode("utf-8")
    assert "No hash-stamped evidence record" in report
