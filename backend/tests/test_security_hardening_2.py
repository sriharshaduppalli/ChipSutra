"""Second hardening pass: API-key scope enforcement, org role escalation, tenant-private
promoted goldens, sandboxed EDA launches, and no built-in secrets."""
from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "chipsutra_test")

import auth_security  # noqa: E402
import eda_exec  # noqa: E402
import orgs as org_model  # noqa: E402
import server  # noqa: E402
import tb_promote  # noqa: E402
from dv_sandbox import SandboxUnavailable  # noqa: E402


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ---------------------------------------------------------------------------
# API keys: scope + project pin, enforced per request
# ---------------------------------------------------------------------------
def _key(scopes, project_id=None):
    return {"id": "k1", "scopes": list(scopes), "project_id": project_id}


def test_read_only_key_cannot_change_state():
    ok = auth_security.api_key_request_allowed
    k = _key(["read"])
    assert ok(k, "GET", "/api/projects")[0]
    assert ok(k, "GET", "/api/generations/g1")[0]
    for method, path in [
        ("POST", "/api/generate/stream"),
        ("DELETE", "/api/projects/p1"),
        ("PUT", "/api/projects/p1"),
        ("POST", "/api/projects/p1/files"),
    ]:
        allowed, why = ok(k, method, path)
        assert not allowed and "read-only" in why, (method, path)


def test_write_scope_allows_writes_and_signoff_needs_its_own_scope():
    ok = auth_security.api_key_request_allowed
    ci = _key(["ci"])
    assert ok(ci, "POST", "/api/generate/stream")[0]
    assert not ok(ci, "POST", "/api/generations/g1/signoff")[0]
    assert ok(_key(["signoff"]), "POST", "/api/generations/g1/signoff")[0]


def test_key_cannot_reach_identity_tenancy_or_key_management():
    ok = auth_security.api_key_request_allowed
    k = _key(["read", "generate", "simulate", "signoff", "ci"])
    assert ok(k, "GET", "/api/auth/me")[0]
    for method, path in [
        ("POST", "/api/auth/logout"),
        ("POST", "/api/auth/change-password"),
        ("POST", "/api/api-keys"),
        ("GET", "/api/api-keys"),
        ("POST", "/api/orgs"),
        ("POST", "/api/orgs/o1/members"),
        ("GET", "/api/workspaces"),
        ("GET", "/api/users"),
    ]:
        assert not ok(k, method, path)[0], (method, path)


def test_pinned_key_is_confined_to_its_project_in_the_path():
    ok = auth_security.api_key_request_allowed
    k = _key(["generate"], project_id="p1")
    assert ok(k, "POST", "/api/projects/p1/files")[0]
    allowed, why = ok(k, "GET", "/api/projects/p2")
    assert not allowed and "different project" in why


def test_no_key_means_no_restriction():
    assert auth_security.api_key_request_allowed(None, "DELETE", "/api/projects/p1")[0]


def _fake_db(project):
    class _Projects:
        async def find_one(self, q, proj=None):
            return dict(project) if q.get("id") == project["id"] else None

    return SimpleNamespace(projects=_Projects(), orgs=None)


def test_key_pin_and_scope_apply_at_every_require_project_call_site(monkeypatch):
    """Routes call require_project() without passing the key. The request context must supply it."""
    project = {"id": "p1", "user_id": "u1"}
    monkeypatch.setattr(server, "db", _fake_db(project))

    async def scenario():
        # No key: owner passes.
        server._REQUEST_API_KEY.set(None)
        assert await server.find_accessible_project("p1", "u1", "editor") is not None
        # Key pinned to a different project: refused even though u1 owns p1.
        server._REQUEST_API_KEY.set(_key(["generate"], project_id="p2"))
        assert await server.find_accessible_project("p1", "u1", "editor") is None
        # Read-only key cannot get editor access.
        server._REQUEST_API_KEY.set(_key(["read"], project_id="p1"))
        assert await server.find_accessible_project("p1", "u1", "editor") is None
        assert await server.find_accessible_project("p1", "u1", "viewer") is not None
        server._REQUEST_API_KEY.set(None)

    _run(scenario())


# ---------------------------------------------------------------------------
# Org roles: no peer or upward grants
# ---------------------------------------------------------------------------
def test_admin_cannot_mint_owners_or_peers_but_owner_can_grant_admin():
    can = org_model.can_assign_role
    assert not can("admin", "owner")
    assert not can("admin", "admin")
    assert can("admin", "signoff_lead")
    assert can("admin", "member")
    assert can("owner", "admin")
    assert not can("owner", "owner")
    assert not can("viewer", "viewer")
    assert not can(None, "viewer")
    assert not can("admin", "nonsense")


# ---------------------------------------------------------------------------
# Promoted goldens are tenant-private
# ---------------------------------------------------------------------------
@pytest.fixture
def promoted_file(tmp_path, monkeypatch):
    path = tmp_path / "promoted.jsonl"
    monkeypatch.setattr(tb_promote, "promoted_path", lambda: path)
    monkeypatch.delenv("CHIPSUTRA_PUBLIC_MODE", raising=False)
    tb_promote.set_tenant("")
    yield path
    tb_promote.set_tenant("")


MODULE = {
    "name": "widget",
    "ports": [
        {"name": "a", "direction": "input", "bits": 4},
        {"name": "y", "direction": "output", "bits": 4},
    ],
}


def _write_row(path, tenant):
    row = {
        "kind": "promoted_golden",
        "dut": "widget",
        "mutant_killed": True,
        "port_sig": tb_promote.port_signature(MODULE),
        "port_names": ["a", "y"],
        "tb_sv": "module widget_tb; endmodule",
    }
    if tenant is not None:
        row["tenant"] = tenant
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")


def test_promoted_bench_is_only_replayed_to_its_own_tenant(promoted_file):
    _write_row(promoted_file, "org-A")
    tb_promote.set_tenant("org-B")
    assert tb_promote.find_promoted(MODULE) is None
    tb_promote.set_tenant("")
    assert tb_promote.find_promoted(MODULE) is None
    tb_promote.set_tenant("org-A")
    assert tb_promote.find_promoted(MODULE) is not None


def test_legacy_untenanted_rows_are_lab_only(promoted_file, monkeypatch):
    _write_row(promoted_file, None)
    assert tb_promote.find_promoted(MODULE) is not None  # single-user lab keeps working
    monkeypatch.setenv("CHIPSUTRA_PUBLIC_MODE", "true")
    assert tb_promote.find_promoted(MODULE) is None  # never shared on a public deploy


# ---------------------------------------------------------------------------
# EDA launches go through the sandbox policy
# ---------------------------------------------------------------------------
def test_native_sandbox_wraps_and_unsandboxed_run_is_unchanged(monkeypatch, tmp_path):
    monkeypatch.delenv("CHIPSUTRA_REQUIRE_SANDBOX", raising=False)
    plain = eda_exec.build_argv(str(tmp_path), ["yosys", "-s", "x.ys"], "none")
    assert plain == {"argv": ["yosys", "-s", "x.ys"], "cwd": str(tmp_path), "mode": "none"}

    wrapped = eda_exec.build_argv(str(tmp_path), ["yosys", "-s", "x.ys"], "native")
    assert wrapped["mode"] == "native"
    assert wrapped["argv"][0] == "bwrap" and "--unshare-net" in wrapped["argv"]


def test_required_sandbox_refuses_to_run_without_one(monkeypatch):
    monkeypatch.setenv("CHIPSUTRA_REQUIRE_SANDBOX", "1")
    monkeypatch.setenv("CHIPSUTRA_SANDBOX", "off")
    with pytest.raises(SandboxUnavailable):
        eda_exec.resolve_mode()


def test_no_route_launches_tools_without_the_sandbox_helper():
    src = (os.path.join(os.path.dirname(__file__), "..", "server.py"))
    text = open(src, encoding="utf-8").read()
    assert "asyncio.create_subprocess_exec" not in text


# ---------------------------------------------------------------------------
# No built-in secrets
# ---------------------------------------------------------------------------
def test_no_default_admin_password_or_signing_literal():
    text = open(os.path.join(os.path.dirname(__file__), "..", "server.py"), encoding="utf-8").read()
    assert 'os.environ.get("ADMIN_PASSWORD", "Admin' not in text
    assert "chipsutra-dev-signoff" not in text


def test_signoff_signing_key_has_no_literal_fallback(monkeypatch):
    monkeypatch.delenv("CHIPSUTRA_SIGNOFF_SIGNING_KEY", raising=False)
    monkeypatch.setattr(server, "JWT_SECRET", "")
    with pytest.raises(RuntimeError):
        server._signoff_signing_secret()
    monkeypatch.setenv("CHIPSUTRA_SIGNOFF_SIGNING_KEY", "k" * 40)
    assert server._signoff_signing_secret() == "k" * 40


def test_tracked_credentials_file_is_gone():
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    assert not os.path.exists(os.path.join(root, "memory", "test_credentials.md"))


def test_http_level_key_enforcement_through_fastapi_dependency(monkeypatch):
    """FastAPI must inject the request into get_current_user, so a read-only key is refused
    on a write method but accepted on a read."""
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    raw, doc = auth_security.mint_api_key(name="ci", owner_id="u1", scopes=["read"])

    class _Keys:
        async def find_one(self, q, proj=None):
            return dict(doc) if q.get("key_hash") == doc["key_hash"] else None

        async def update_one(self, *a, **kw):
            pass

    class _Users:
        async def find_one(self, q, proj=None):
            return {"id": "u1", "email": "u@x.io"}

    monkeypatch.setattr(server, "db", SimpleNamespace(api_keys=_Keys(), users=_Users()))

    app = FastAPI()

    @app.get("/api/projects")
    async def list_p(user=Depends(server.get_current_user)):
        return {"ok": True}

    @app.post("/api/projects/p1/files")
    async def add_f(user=Depends(server.get_current_user)):
        return {"ok": True}

    c = TestClient(app)
    h = {"Authorization": f"Bearer {raw}"}
    assert c.get("/api/projects", headers=h).status_code == 200
    r = c.post("/api/projects/p1/files", headers=h)
    assert r.status_code == 403 and "read-only" in r.json()["detail"]
