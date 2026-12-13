"""Organisations, entitlements and seats.

The prior state: workspaces were collaboration only — members[], a hardcoded
seat_limit of 5, and projects owned by user_id. There was no billing unit, no
plan, and no entitlement check. These tests pin the commercial layer.
"""
import pytest

from orgs import (
    DEFAULT_PLAN,
    OrgError,
    PLANS,
    add_member,
    change_plan,
    entitlement,
    feature_enabled,
    find_member,
    list_plans,
    new_org,
    plan_spec,
    remove_member,
    role_at_least,
    seat_status,
)


def _org(**over):
    kw = dict(name="Acme Silicon", owner_id="u1", owner_email="owner@acme.com")
    kw.update(over)
    return new_org(**kw)


# ---------------- creation ----------------
def test_org_starts_with_owner_seated():
    o = _org()
    assert o["plan"] == DEFAULT_PLAN
    assert o["status"] == "active"
    assert o["seats_used"] == 1
    assert find_member(o, "u1")["role"] == "owner"


def test_org_slug_is_url_safe():
    o = _org(name="Acme  Silicon / Labs!!")
    assert " " not in o["slug"] and "/" not in o["slug"]
    assert o["slug"].startswith("acme-silicon-labs")


def test_org_requires_a_name():
    with pytest.raises(OrgError):
        new_org(name="   ", owner_id="u1")


def test_org_rejects_unknown_plan():
    with pytest.raises(OrgError):
        _org(plan="platinum")


def test_each_org_gets_a_distinct_id():
    assert _org()["id"] != _org()["id"]


# ---------------- plans ----------------
def test_plans_are_listed_with_ids():
    plans = list_plans()
    assert {p["id"] for p in plans} == set(PLANS)
    assert all("features" in p for p in plans)


def test_unknown_plan_falls_back_to_default_not_crash():
    assert plan_spec("nonsense") == PLANS[DEFAULT_PLAN]


def test_enterprise_has_unlimited_seats():
    assert plan_spec("enterprise")["seats"] == 0


# ---------------- entitlements ----------------
def test_no_org_denies_everything_with_a_reason():
    e = entitlement(None, "sv_tb")
    assert e["allowed"] is False
    assert "organisation" in e["reason"]


def test_suspended_org_denies():
    o = _org()
    o["status"] = "suspended"
    e = entitlement(o, "sv_tb")
    assert e["allowed"] is False
    assert "suspended" in e["reason"]


def test_free_plan_has_a_daily_generation_cap():
    e = entitlement(_org(), "generations_per_day")
    assert e["allowed"] is True
    assert e["value"] == PLANS["free"]["generations_per_day"]


def test_paid_plan_generation_cap_is_unlimited():
    e = entitlement(_org(plan="team"), "generations_per_day")
    assert e["value"] is None, "0 must mean unlimited, not zero"
    assert e["limit"] == 0


def test_feature_present_in_plan_is_allowed():
    assert feature_enabled(_org(plan="team"), "uvm_tb") is True


def test_feature_absent_from_plan_is_denied_with_reason():
    e = entitlement(_org(), "commercial_sim")
    assert e["allowed"] is False
    assert "Free" in e["reason"]


def test_enterprise_only_features():
    ent = _org(plan="enterprise")
    for feat in ("sso", "audit_log", "on_prem", "commercial_sim"):
        assert feature_enabled(ent, feat) is True, feat


# ---------------- seats ----------------
def test_seat_limit_is_enforced_on_invite():
    o = _org()  # free = 3 seats, owner takes 1
    o = add_member(o, user_id="u2", email="a@acme.com")
    o = add_member(o, user_id="u3", email="b@acme.com")
    with pytest.raises(OrgError) as exc:
        add_member(o, user_id="u4", email="c@acme.com")
    assert "seat limit" in str(exc.value).lower()


def test_duplicate_member_is_rejected():
    o = _org()
    with pytest.raises(OrgError) as exc:
        add_member(o, user_id="u1")
    assert "already" in str(exc.value).lower()


def test_unknown_role_is_rejected():
    with pytest.raises(OrgError):
        add_member(_org(), user_id="u9", role="superuser")


def test_adding_a_member_updates_seat_count():
    o = add_member(_org(), user_id="u2")
    assert o["seats_used"] == 2
    assert seat_status(o)["used"] == 2
    assert seat_status(o)["remaining"] == 1


def test_owner_cannot_be_removed():
    with pytest.raises(OrgError) as exc:
        remove_member(_org(), "u1")
    assert "owner" in str(exc.value).lower()


def test_removing_a_member_frees_a_seat():
    o = add_member(_org(), user_id="u2")
    o = remove_member(o, "u2")
    assert o["seats_used"] == 1
    assert find_member(o, "u2") is None


def test_removing_a_non_member_is_an_error():
    with pytest.raises(OrgError):
        remove_member(_org(), "ghost")


def test_downgrade_does_not_delete_members():
    """Downgrading may leave an org over its cap; it must never drop people."""
    o = _org(plan="team")
    for i in range(4):
        o = add_member(o, user_id=f"u{i+10}", email=f"{i}@acme.com")
    o = change_plan(o, "free")  # free = 3 seats, org now has 5 members
    assert len(o["members"]) == 5, "downgrade must not remove anyone"
    st = seat_status(o)
    assert st["over_limit"] is True
    assert st["remaining"] == 0


def test_downgrade_blocks_new_seats():
    o = _org(plan="team")
    for i in range(4):
        o = add_member(o, user_id=f"v{i}", email=f"{i}@acme.com")
    o = change_plan(o, "free")
    with pytest.raises(OrgError):
        add_member(o, user_id="v99")


def test_change_plan_rejects_unknown():
    with pytest.raises(OrgError):
        change_plan(_org(), "ultra")


# ---------------- roles ----------------
def test_role_ordering():
    assert role_at_least("owner", "admin") is True
    assert role_at_least("admin", "owner") is False
    assert role_at_least("viewer", "viewer") is True
    assert role_at_least(None, "viewer") is False


# ---------------- billing ----------------
def test_billing_ref_is_optional_for_self_host():
    """Self-hosted and trial orgs must work with no payment provider."""
    o = _org()
    assert o["billing_ref"] is None


def test_billing_ref_is_preserved_for_reconciliation():
    o = _org(billing_ref="sub_12345")
    assert o["billing_ref"] == "sub_12345"
