"""Comprehensive regression tests for zero-cost enterprise hardening.

Covers:
1. Shared `core/` helpers & `tb_staged.checker_not_circular` collision fix
2. Strict multi-tenant isolation in `learning_loop` & `exemplar_memory`
3. Organisation plan-escalation guard, `signoff_lead` RBAC, and `org_id` ACLs
4. `auth_security` (ephemeral hashes, OAuth HMAC CSRF state, right-to-left XFF IP,
   scoped `cs_key_*` API keys, `token_version` session revocation, `PUBLIC_MODE` leak guard)
5. Bounded `compute_guard` semaphores & per-user fairness
6. Ed25519 cryptographic signatures & tamper detection on `signoff_evidence`
7. Tamper-evident SHA-256 hash chain in `audit_log`
8. Pluggable `rules` BYOL registry (built-in + custom JSON pack + `CHIPSUTRA_RULES_OFF`)
9. `storage_provider` local path-traversal rejection
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "chipsutra_test")

import auth_security  # noqa: E402
import exemplar_memory  # noqa: E402
import learning_loop  # noqa: E402
import orgs as org_model  # noqa: E402
import server  # noqa: E402
import storage_provider  # noqa: E402
from audit_log import build_audit_entry, verify_audit_chain  # noqa: E402
from compute_guard import (  # noqa: E402
    ComputeBusyError,
    acquire_compute_slot,
    compute_pool_status,
    reset_compute_pools,
)
from core.names import safe_basename, safe_source_name  # noqa: E402
from core.numbers import as_int  # noqa: E402
from core.sv import ports_brief  # noqa: E402
from core.timeutil import now_iso  # noqa: E402
from rules.builtin import BUILTIN_RULES  # noqa: E402
from rules.registry import (  # noqa: E402
    RuleRegistry,
    _disabled_from_env,
    default_registry,
    load_pack_file,
)
from signoff_evidence import build_record, sign_record, verify_record  # noqa: E402
from tb_staged import checker_not_circular  # noqa: E402


def _run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# 1. Core primitives & checker_not_circular
# ---------------------------------------------------------------------------
def test_core_primitives_and_checker_not_circular():
    ts = now_iso()
    assert "T" in ts and (ts.endswith("+00:00") or ts.endswith("Z"))

    assert as_int("0x10") == 16
    assert as_int("32'hFF") == 255
    assert as_int("8'b1010") == 10
    assert as_int("bad", 7) == 7

    assert safe_source_name("../../etc/passwd") == "passwd.sv"
    assert safe_basename("sub/dir/alu.v") == "alu.v"
    assert "clk" in ports_brief([{"direction": "input", "name": "clk", "width": 1}])

    assert checker_not_circular("  expected = y;\n") is False
    assert checker_not_circular("    expected <= vif.count;") is False
    assert checker_not_circular("  expected = expected + 1'b1;") is True


# ---------------------------------------------------------------------------
# 2. Multi-tenant isolation in learning_loop & exemplar_memory
# ---------------------------------------------------------------------------
def test_exemplar_memory_strict_tenant_isolation(monkeypatch, tmp_path):
    monkeypatch.setenv("CHIPSUTRA_LEARNING_DIR", str(tmp_path))
    ports = [
        {"direction": "input", "name": "clk", "bits": 1},
        {"direction": "output", "name": "count", "bits": 8},
    ]

    learning_loop.record_experience(
        generation_id="gen-org-a",
        project_id="p-a",
        tenant_id=learning_loop.tenant_key(org_id="orgA", user_id="uA"),
        dut_name="secret_crypto_core",
        ports=ports,
        protocol="axi_lite",
        claim={"label": "golden"},
        final_sv="class secret_orgA_scoreboard; logic [127:0] proprietary_key; endclass",
        learning={"sim_pass": True, "lint_ok": True, "kill_rate": 1.0},
    )
    learning_loop.record_failfix_pair(
        generation_id="gen-org-a",
        tenant_id=learning_loop.tenant_key(org_id="orgA", user_id="uA"),
        dut_name="secret_crypto_core",
        protocol="axi_lite",
        stage="compile_repair",
        before_sv="bad",
        after_sv="good",
        errors=["%Error: secret_orgA_internal_signal undeclared"],
        category="undeclared",
        verified=True,
    )

    learning_loop.record_experience(
        generation_id="gen-public",
        project_id="p-pub",
        tenant_id="system",
        public_golden=True,
        dut_name="public_axi_counter",
        ports=ports,
        protocol="axi_lite",
        claim={"label": "golden"},
        final_sv="class public_scoreboard; endclass",
        learning={"sim_pass": True, "lint_ok": True, "kill_rate": 1.0},
    )

    ex_b = exemplar_memory.find_exemplars(
        protocol="axi_lite", ports=ports, k=5, tenant_id="org:orgB"
    )
    assert all("secret_orgA" not in e["excerpt"] for e in ex_b)
    assert any("public_scoreboard" in e["excerpt"] for e in ex_b)

    rf_b = exemplar_memory.recurring_failures(protocol="axi_lite", tenant_id="org:orgB")
    assert all("secret_orgA" not in r for r in rf_b)

    ex_c = exemplar_memory.find_exemplars(
        protocol="axi_lite", ports=ports, k=5, tenant_id="user:uC"
    )
    assert all("secret_orgA" not in e["excerpt"] for e in ex_c)

    ex_none = exemplar_memory.find_exemplars(
        protocol="axi_lite", ports=ports, k=5, tenant_id=None
    )
    assert all("secret_orgA" not in e["excerpt"] for e in ex_none)

    ex_a = exemplar_memory.find_exemplars(
        protocol="axi_lite", ports=ports, k=5, tenant_id="org:orgA"
    )
    assert any("secret_orgA_scoreboard" in e["excerpt"] for e in ex_a)


# ---------------------------------------------------------------------------
# 3. Org plan-escalation protection, policy & signoff_lead RBAC
# ---------------------------------------------------------------------------
def test_org_plan_escalation_and_signoff_lead_rbac(monkeypatch):
    assert org_model.can_self_assign_plan("free", is_platform_admin=False) is True
    assert org_model.can_self_assign_plan("enterprise", is_platform_admin=False) is False
    assert org_model.can_self_assign_plan("enterprise", is_platform_admin=True) is True

    ent_org = org_model.new_org(
        name="Acme", owner_id="u1", owner_email="ceo@acme.io", plan="enterprise"
    )
    assert org_model.org_allows_learning(ent_org) is False
    free_org = org_model.new_org(
        name="Indie", owner_id="u1", owner_email="dev@indie.io", plan="free"
    )
    assert org_model.org_allows_learning(free_org) is True

    assert org_model.role_at_least("member", "signoff_lead") is False
    assert org_model.role_at_least("signoff_lead", "signoff_lead") is True
    assert org_model.role_at_least("admin", "signoff_lead") is True

    user_regular = {"id": "u_reg", "email": "reg@x.com", "role": "engineer"}
    with pytest.raises(server.HTTPException) as exc:
        _run(
            server.create_org(
                server.OrgIn(name="Sneaky", plan="enterprise"),
                request=None,
                user=user_regular,
            )
        )
    assert exc.value.status_code == 403

    class _FakeColl:
        def __init__(self, docs=None):
            self.docs = {d["id"]: dict(d) for d in (docs or [])}

        async def find_one(self, q, proj=None):
            if "id" in q:
                d = self.docs.get(q["id"])
                return dict(d) if d else None
            return None

        async def update_one(self, q, upd):
            d = self.docs.get(q.get("id"))
            if d and "$set" in upd:
                d.update(upd["$set"])

        async def insert_one(self, doc):
            self.docs[doc["id"]] = dict(doc)

        def find(self, *a, **kw):
            class _Cur:
                def sort(self, *s):
                    return self

                async def to_list(self, n):
                    return []

            return _Cur()

    org_doc = org_model.new_org(
        name="Acme", owner_id="u_reg", owner_email="reg@x.com", plan="free"
    )
    org_doc["members"].append({"user_id": "u_mem", "email": "mem@x.com", "role": "member"})
    org_doc["members"].append(
        {"user_id": "u_lead", "email": "lead@x.com", "role": "signoff_lead"}
    )

    fake_db = SimpleNamespace(
        orgs=_FakeColl([org_doc]),
        projects=_FakeColl(
            [
                {
                    "id": "p_org",
                    "user_id": "u_reg",
                    "org_id": org_doc["id"],
                    "collaborators": [],
                }
            ]
        ),
        generations=_FakeColl(
            [
                {
                    "id": "g_org",
                    "project_id": "p_org",
                    "module": "testbench",
                    "learning": {},
                }
            ]
        ),
        audit_logs=_FakeColl([]),
    )
    monkeypatch.setattr(server, "db", fake_db)
    monkeypatch.setenv("CHIPSUTRA_BILLING_WEBHOOK_SECRET", "whsec_test_secret")

    req_unauth = SimpleNamespace(
        headers={},
        client=SimpleNamespace(host="127.0.0.1"),
        body=lambda: asyncio.sleep(0, result=b""),
    )
    # Make body awaitable
    async def _empty_body():
        return b""

    req_unauth.body = _empty_body

    with pytest.raises(server.HTTPException) as exc2:
        _run(
            server.set_org_plan(
                org_doc["id"],
                server.OrgPlanIn(plan="enterprise"),
                request=req_unauth,
                x_billing_signature=None,
                user=user_regular,
            )
        )
    assert exc2.value.status_code == 403

    plan_body = b'{"plan":"team"}'
    good_sig = hmac.new(b"whsec_test_secret", plan_body, hashlib.sha256).hexdigest()

    async def _plan_body():
        return plan_body

    req_signed = SimpleNamespace(
        headers={"x-billing-signature": f"sha256={good_sig}"},
        client=SimpleNamespace(host="127.0.0.1"),
        body=_plan_body,
    )
    upgraded = _run(
        server.set_org_plan(
            org_doc["id"],
            server.OrgPlanIn(plan="team"),
            request=req_signed,
            x_billing_signature=f"sha256={good_sig}",
            user=user_regular,
        )
    )
    assert upgraded["plan"] == "team"

    with pytest.raises(server.HTTPException) as exc3:
        _run(server._load_gen_for_edit("g_org", {"id": "u_mem", "email": "mem@x.com"}))
    assert exc3.value.status_code == 403

    loaded = _run(server._load_gen_for_edit("g_org", {"id": "u_lead", "email": "lead@x.com"}))
    assert loaded["id"] == "g_org"


# ---------------------------------------------------------------------------
# 4. Auth security: tokens, OAuth state CSRF, XFF IP guard, API keys, PUBLIC_MODE
# ---------------------------------------------------------------------------
def test_auth_security_tokens_oauth_ip_and_api_keys():
    tok = auth_security.mint_ephemeral_token(ttl_minutes=15)
    assert tok["raw"] != tok["token_hash"]
    assert auth_security.token_hash_valid(
        stored_hash=tok["token_hash"],
        stored_expires_at=tok["expires_at"],
        provided_raw=tok["raw"],
    )
    assert not auth_security.token_hash_valid(
        stored_hash=tok["token_hash"],
        stored_expires_at=tok["expires_at"],
        provided_raw="wrong-token",
    )
    future = datetime.now(timezone.utc) + timedelta(hours=2)
    assert not auth_security.token_hash_valid(
        stored_hash=tok["token_hash"],
        stored_expires_at=tok["expires_at"],
        provided_raw=tok["raw"],
        now=future,
    )

    st = auth_security.create_oauth_state("jwt-secret-123", ttl_seconds=300, now_ts=1_700_000_000)
    assert auth_security.verify_oauth_state(st, "jwt-secret-123", now_ts=1_700_000_100) is True
    assert auth_security.verify_oauth_state(st, "wrong-secret", now_ts=1_700_000_100) is False
    assert auth_security.verify_oauth_state(st, "jwt-secret-123", now_ts=1_700_001_000) is False

    ip_direct = auth_security.extract_client_ip(
        peer_host="203.0.113.55",
        x_forwarded_for="1.1.1.1",
        trusted_cidrs_raw="10.0.0.0/8,127.0.0.0/8",
    )
    assert ip_direct == "203.0.113.55"

    ip_proxied = auth_security.extract_client_ip(
        peer_host="10.0.1.9",
        x_forwarded_for="1.1.1.1, 198.51.100.42, 10.0.2.3",
        trusted_cidrs_raw="10.0.0.0/8,127.0.0.0/8",
    )
    assert ip_proxied == "198.51.100.42"

    raw_key, doc = auth_security.mint_api_key(
        name="GitHub PR Gate",
        owner_id="u1",
        project_id="proj-42",
        scopes=["read", "ci"],
        expires_days=30,
    )
    assert auth_security.is_api_key_token(raw_key)
    assert doc["key_hash"] == auth_security.hash_secret_token(raw_key)
    assert raw_key not in json.dumps(doc)

    ok_ci, _ = auth_security.validate_api_key_doc(
        doc, required_scope="ci", project_id="proj-42"
    )
    assert ok_ci is True
    ok_gen, reason_gen = auth_security.validate_api_key_doc(
        doc, required_scope="generate", project_id="proj-42"
    )
    assert ok_gen is False and "generate" in reason_gen
    ok_proj, _ = auth_security.validate_api_key_doc(
        doc, required_scope="ci", project_id="other-proj"
    )
    assert ok_proj is False


def test_public_mode_hides_verify_link_hint_and_logout_revokes_jwt(monkeypatch):
    user_doc = {
        "id": "u_pub",
        "email": "user@corp.com",
        "name": "User",
        "role": "engineer",
        "token_version": 0,
    }

    class _Users:
        async def find_one(self, q, proj=None):
            if q.get("id") == "u_pub":
                return dict(user_doc)
            return None

        async def update_one(self, q, upd):
            if "$set" in upd:
                user_doc.update(upd["$set"])
            if "$inc" in upd:
                for k, v in upd["$inc"].items():
                    user_doc[k] = int(user_doc.get(k, 0)) + int(v)
            if "$unset" in upd:
                for k in upd["$unset"]:
                    user_doc.pop(k, None)

    class _Audit:
        def find(self, *a, **kw):
            class _C:
                def sort(self, *s):
                    return self

                async def to_list(self, n):
                    return []

            return _C()

        async def insert_one(self, d):
            pass

        async def find_one(self, *a, **kw):
            return None

    monkeypatch.setattr(server, "db", SimpleNamespace(users=_Users(), audit_logs=_Audit()))
    monkeypatch.setattr(server, "PUBLIC_MODE", True)

    req = SimpleNamespace(headers={}, client=SimpleNamespace(host="127.0.0.1"))
    resp = _run(server.send_verify(request=req, user=user_doc))
    assert "verify_link_hint" not in resp
    assert user_doc.get("email_verify_hash")

    jwt_tok = server.create_access_token("u_pub", "user@corp.com", token_version=0)
    authed = _run(server.get_current_user(authorization=f"Bearer {jwt_tok}"))
    assert authed["id"] == "u_pub"

    _run(server.logout(request=req, user=authed))
    assert user_doc["token_version"] == 1
    with pytest.raises(server.HTTPException) as exc:
        _run(server.get_current_user(authorization=f"Bearer {jwt_tok}"))
    assert exc.value.status_code == 401


# ---------------------------------------------------------------------------
# 5. Compute guard concurrency & per-user fairness
# ---------------------------------------------------------------------------
def test_compute_guard_concurrency_and_per_user_limits(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_MAX_CONCURRENT_LLM", "1")
    monkeypatch.setenv("CHIPSUTRA_MAX_ACTIVE_JOBS_PER_USER", "1")
    reset_compute_pools()

    async def _exercise():
        async with acquire_compute_slot("llm", user_id="u1", timeout_s=0.1) as info:
            assert info["active"] == 1
            st = compute_pool_status()
            assert st["pools"]["llm"]["active"] == 1

            with pytest.raises(ComputeBusyError) as e_user:
                async with acquire_compute_slot("llm", user_id="u1", timeout_s=0.05):
                    pass
            assert "active verification job" in str(e_user.value)

            with pytest.raises(ComputeBusyError) as e_pool:
                async with acquire_compute_slot("llm", user_id="u2", timeout_s=0.05):
                    pass
            assert e_pool.value.pool == "llm"

        after = compute_pool_status()
        assert after["pools"]["llm"]["active"] == 0
        assert after["pools"]["llm"]["completed"] == 1

    _run(_exercise())
    reset_compute_pools()


# ---------------------------------------------------------------------------
# 6. Cryptographic Ed25519 sign-off signatures
# ---------------------------------------------------------------------------
def test_signoff_ed25519_signature_and_tamper_detection():
    rec = build_record(
        dut_name="fifo_sync",
        profile="readiness",
        claim_label="golden",
        simulator={"engine": "verilator", "version": "5.032"},
        compile_ok=True,
        sim_pass=True,
        mutation={"kill_rate": 1.0, "total": 4},
        coverage={"overall": 92.0},
        today=date.today(),
    )
    signed = sign_record(
        rec,
        signed_by="lead@chipsutra.io",
        note="Block-level DV accepted",
        signer_user_id="u_lead",
        signer_email="lead@chipsutra.io",
        signing_secret="unit-test-ed25519-seed",
    )
    sig = signed["signature"]
    assert sig["scheme"] == "ed25519"
    assert sig.get("ed25519_sig") and sig.get("public_key")

    ver = verify_record(signed)
    assert ver["ok"] is True
    assert ver["crypto_verified"] is True

    tampered = json.loads(json.dumps(signed))
    tampered["signature"]["signed_by"] = "attacker@evil.io"
    ver_bad = verify_record(tampered)
    assert ver_bad["ok"] is False
    assert ver_bad["crypto_verified"] is False


# ---------------------------------------------------------------------------
# 7. Tamper-evident SHA-256 audit log chain
# ---------------------------------------------------------------------------
def test_audit_log_hash_chain_and_tamper_detection():
    e1 = build_audit_entry(
        seq=1, prev_hash="GENESIS", action="org.created", actor_id="u1", org_id="o1"
    )
    e2 = build_audit_entry(
        seq=2,
        prev_hash=e1["entry_hash"],
        action="org.member_added",
        actor_id="u1",
        org_id="o1",
    )
    e3 = build_audit_entry(
        seq=3,
        prev_hash=e2["entry_hash"],
        action="signoff.record_signed",
        actor_id="u2",
        org_id="o1",
    )
    clean = verify_audit_chain([e1, e2, e3])
    assert clean["ok"] is True
    assert clean["checked"] == 3

    tampered = [dict(e1), {**e2, "action": "org.plan_changed"}, dict(e3)]
    bad = verify_audit_chain(tampered)
    assert bad["ok"] is False
    assert bad["broken_at_seq"] == 2


# ---------------------------------------------------------------------------
# 8. Pluggable BYOL rule registry
# ---------------------------------------------------------------------------
def test_pluggable_rule_registry_and_custom_json_pack(monkeypatch, tmp_path):
    custom_pack = tmp_path / "acme_rules.json"
    custom_pack.write_text(
        json.dumps(
            {
                "pack": "acme.corp",
                "rules": [
                    {
                        "id": "ACME-001",
                        "severity": "error",
                        "target": "rtl",
                        "summary": "Forbid latch inference via `always @(*)` in Acme RTL.",
                        "pattern": r"\balways\s*@\s*\(\s*\*\s*\)",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    loaded = load_pack_file(custom_pack)
    assert len(loaded) == 1 and loaded[0].id == "ACME-001"

    monkeypatch.setenv("CHIPSUTRA_RULE_PACKS", str(custom_pack))
    monkeypatch.setenv("CHIPSUTRA_RULES_OFF", "CS-RTL-002")
    reg = default_registry()
    off = _disabled_from_env()

    ids = {r["id"]: r for r in reg.list_rules(disabled_ids=off)}
    assert "ACME-001" in ids and ids["ACME-001"]["enabled"] is True
    assert ids["CS-RTL-002"]["enabled"] is False

    findings = reg.evaluate(
        "module m; always @(*) a = b; endmodule", target="rtl", disabled_ids=off
    )
    assert any(f.rule_id == "ACME-001" for f in findings)

    tb_findings = RuleRegistry(BUILTIN_RULES).evaluate(
        "module tb; assert property (@(posedge clk) 1'b1); endmodule", target="tb"
    )
    assert any(f.rule_id == "CS-SVA-001" for f in tb_findings)


# ---------------------------------------------------------------------------
# 9. Storage path-traversal guard
# ---------------------------------------------------------------------------
def test_storage_provider_rejects_path_traversal(monkeypatch, tmp_path):
    monkeypatch.setattr(storage_provider, "LOCAL_ROOT", tmp_path.resolve())
    monkeypatch.setattr(storage_provider, "_active_mode", "local")

    storage_provider.put_object("projects/p1/waves.vcd", b"$date\n$end\n")
    data, _ = storage_provider.get_object("projects/p1/waves.vcd")
    assert data.startswith(b"$date")

    for malicious in [
        "../secret.env",
        "projects/../../etc/passwd",
        "..\\..\\Windows\\win.ini",
        "/etc/shadow",
        "C:/Windows/System32/cmd.exe",
        "projects/p1/evil\x00.sv",
    ]:
        with pytest.raises(ValueError):
            storage_provider.put_object(malicious, b"boom")
        with pytest.raises(ValueError):
            storage_provider.get_object(malicious)
