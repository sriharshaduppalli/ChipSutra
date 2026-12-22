"""CHIPSUTRA_SIGNUP_ALLOWLIST gates account creation on deployments that run untrusted RTL."""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import server
from core.signup import SIGNUP_ALLOWLIST_ENV, signup_allowed, signup_restricted


@pytest.fixture
def allowlist(monkeypatch):
    def _set(value):
        if value is None:
            monkeypatch.delenv(SIGNUP_ALLOWLIST_ENV, raising=False)
        else:
            monkeypatch.setenv(SIGNUP_ALLOWLIST_ENV, value)
    return _set


def test_unset_or_blank_leaves_signup_open(allowlist):
    for value in (None, "", " , ;"):
        allowlist(value)
        assert not signup_restricted()
        assert signup_allowed("anyone@example.com")


def test_emails_and_domains(allowlist):
    allowlist(" Owner@ChipSutra.org ; @team.example.com, ")
    assert signup_restricted()
    assert signup_allowed("owner@chipsutra.org")
    assert signup_allowed("OWNER@chipsutra.org")
    assert signup_allowed("dev@team.example.com")
    assert not signup_allowed("other@chipsutra.org")
    assert not signup_allowed("dev@sub.team.example.com")
    assert not signup_allowed("dev@team.example.com.evil.io")
    assert not signup_allowed("a@b@team.example.com")
    assert not signup_allowed("")


class _Users:
    def __init__(self, existing=()):
        self.docs = {e: {"id": f"id-{e}", "email": e, "role": "user", "token_version": 0} for e in existing}
        self.inserted = []

    async def find_one(self, q, proj=None):
        return self.docs.get(q.get("email"))

    async def insert_one(self, doc):
        self.inserted.append(doc)
        self.docs[doc["email"]] = doc

    async def update_one(self, *a, **kw):
        pass


def _client(monkeypatch, users):
    monkeypatch.setattr(server, "db", SimpleNamespace(users=users))
    monkeypatch.setattr(server, "_rate_limit", lambda *a, **kw: None)
    return TestClient(server.app)


def _register(client, email):
    return client.post("/api/auth/register", json={"email": email, "password": "S3cure-pass-123", "name": "T"})


def test_register_refuses_unlisted_email(monkeypatch, allowlist):
    allowlist("owner@chipsutra.org")
    users = _Users()
    r = _register(_client(monkeypatch, users), "stranger@example.com")
    assert r.status_code == 403 and "restricted" in r.json()["detail"]
    assert users.inserted == []


def test_register_accepts_listed_email(monkeypatch, allowlist):
    allowlist("@chipsutra.org")
    users = _Users()
    r = _register(_client(monkeypatch, users), "owner@chipsutra.org")
    assert r.status_code == 200, r.text
    assert [d["email"] for d in users.inserted] == ["owner@chipsutra.org"]


def test_google_signup_refuses_new_unlisted_user(monkeypatch, allowlist):
    allowlist("owner@chipsutra.org")
    users = _Users()
    monkeypatch.setattr(server, "db", SimpleNamespace(users=users))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(server._issue_google_user_token({"email": "stranger@example.com"}))
    assert exc.value.status_code == 403
    assert users.inserted == []


def test_existing_user_still_signs_in_with_google(monkeypatch, allowlist):
    allowlist("owner@chipsutra.org")
    users = _Users(existing=["early@example.com"])
    monkeypatch.setattr(server, "db", SimpleNamespace(users=users))
    out = asyncio.run(server._issue_google_user_token({"email": "early@example.com"}))
    assert out["user"]["email"] == "early@example.com" and users.inserted == []
