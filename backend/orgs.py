"""Organisations, entitlements, seats and billing.

Why this exists
---------------
`workspaces` were a collaboration feature: a list of members, a hardcoded
`seat_limit: 5`, and projects still owned by `user_id`. That is not a commercial
tenant. You cannot bill an org, cannot enforce a plan, cannot hand over projects
when an employee leaves, and cannot answer an enterprise security questionnaire
about identity.

This module adds the missing layer without disturbing the collaboration one:

  org      — the billing and ownership unit. Projects belong to an org.
  plan     — what the org is entitled to (quotas, features, seat cap).
  seat     — a member occupying a licensed position.
  billing  — a provider-neutral subscription record; Stripe plugs in later.

Design rules
------------
- Entitlements are *checked*, never assumed. `entitlement()` returns a concrete
  value or a denial with a reason.
- Seat limits are enforced on invite, not silently allowed.
- Plan downgrade never deletes data; it just stops new usage.
- Nothing here talks to a payment provider. `billing_ref` records the external
  id so a webhook can reconcile, and the app works with `billing_ref=None`
  for self-hosted and trial use.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------
# Keep this readable and boring: an operator can reason about it without a
# spreadsheet. Quotas of 0 mean unlimited.
PLANS: Dict[str, Dict[str, Any]] = {
    "free": {
        "label": "Free",
        "seats": 3,
        "generations_per_day": 20,
        "projects": 3,
        "features": ["sv_tb", "coverage", "evidence_record"],
        "support": "community",
    },
    "team": {
        "label": "Team",
        "seats": 25,
        "generations_per_day": 0,
        "projects": 0,
        "features": [
            "sv_tb", "uvm_tb", "coverage", "evidence_record", "durable_jobs",
            "regression", "cdc", "formal",
        ],
        "support": "email",
    },
    "enterprise": {
        "label": "Enterprise",
        "seats": 0,
        "generations_per_day": 0,
        "projects": 0,
        "features": [
            "sv_tb", "uvm_tb", "coverage", "evidence_record", "durable_jobs",
            "regression", "cdc", "formal", "commercial_sim", "sso", "audit_log",
            "on_prem", "custom_vip",
        ],
        "support": "named_engineer",
    },
}

DEFAULT_PLAN = "free"


def plan_spec(plan: str) -> Dict[str, Any]:
    return PLANS.get((plan or DEFAULT_PLAN).lower(), PLANS[DEFAULT_PLAN])


def list_plans() -> List[Dict[str, Any]]:
    return [{"id": pid, **spec} for pid, spec in PLANS.items()]


from core.timeutil import now_iso as _now


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return s[:40] or "org"


# ---------------------------------------------------------------------------
# Entitlements
# ---------------------------------------------------------------------------
def entitlement(org: Optional[dict], name: str) -> Dict[str, Any]:
    """Resolve one entitlement to a concrete value or a denial.

    Returns {allowed, value, limit, reason}. `value` is None when unlimited.
    """
    if not org:
        return {
            "allowed": False,
            "value": None,
            "limit": None,
            "reason": "no organisation — create or join one first",
        }
    if str(org.get("status") or "active").lower() not in ("active", "trialing"):
        return {
            "allowed": False,
            "value": None,
            "limit": None,
            "reason": f"organisation is {org.get('status')}",
        }

    spec = plan_spec(org.get("plan") or DEFAULT_PLAN)
    key = (name or "").strip().lower()

    if key in ("generations_per_day", "generations"):
        limit = int(spec.get("generations_per_day") or 0)
        return {"allowed": True, "value": None if limit == 0 else limit, "limit": limit, "reason": ""}

    if key in ("seats", "seat_limit"):
        limit = int(spec.get("seats") or 0)
        used = len(org.get("members") or [])
        allowed = True if limit == 0 else used < limit
        return {
            "allowed": allowed,
            "value": None if limit == 0 else max(0, limit - used),
            "limit": limit,
            "reason": "" if allowed else f"seat limit {limit} reached ({used} in use)",
        }

    if key in ("projects",):
        limit = int(spec.get("projects") or 0)
        return {"allowed": True, "value": None if limit == 0 else limit, "limit": limit, "reason": ""}

    # Feature flag.
    has = key in (spec.get("features") or [])
    return {
        "allowed": has,
        "value": has,
        "limit": None,
        "reason": "" if has else f"'{name}' is not included in the {spec.get('label')} plan",
    }


def feature_enabled(org: Optional[dict], name: str) -> bool:
    return bool(entitlement(org, name).get("allowed"))


# ---------------------------------------------------------------------------
# Document shapes
# ---------------------------------------------------------------------------
class OrgError(ValueError):
    """A request that cannot be satisfied; the caller maps it to a 4xx."""


def new_org(
    *,
    name: str,
    owner_id: str,
    owner_email: str = "",
    plan: str = DEFAULT_PLAN,
    billing_ref: Optional[str] = None,
    allow_model_learning: Optional[bool] = None,
) -> Dict[str, Any]:
    """Create an org document owned by `owner_id`."""
    clean = (name or "").strip()
    if not clean:
        raise OrgError("organisation name is required")
    plan_l = (plan or DEFAULT_PLAN).lower()
    if plan_l not in PLANS:
        raise OrgError(f"unknown plan '{plan}'")
    oid = str(uuid.uuid4())
    # Paid/commercial orgs default to zero disk-learning capture unless opted in.
    default_learn = (plan_l == "free") if allow_model_learning is None else bool(allow_model_learning)
    return {
        "id": oid,
        "slug": f"{_slug(clean)}-{oid[:6]}",
        "name": clean,
        "plan": plan_l,
        "status": "active",
        "owner_id": owner_id,
        "members": [
            {"user_id": owner_id, "email": (owner_email or "").lower(), "role": "owner"}
        ],
        "billing_ref": billing_ref,
        "seats_used": 1,
        "allow_model_learning": default_learn,
        "created_at": _now(),
        "updated_at": _now(),
    }


ROLE_ORDER = {"viewer": 0, "member": 1, "signoff_lead": 2, "admin": 3, "owner": 4}


def can_self_assign_plan(
    target_plan: str,
    *,
    is_platform_admin: bool = False,
    billing_verified: bool = False,
) -> bool:
    """Prevent unbilled self-upgrade to paid plans (`team` / `enterprise`).

    Self-service callers may always create or downgrade to `free`. Moving onto
    a paid tier requires either a platform admin or a verified billing webhook.
    """
    plan_l = (target_plan or DEFAULT_PLAN).strip().lower()
    if plan_l not in PLANS:
        return False
    if plan_l == DEFAULT_PLAN:
        return True
    return bool(is_platform_admin or billing_verified)


def org_allows_learning(org: Optional[dict]) -> bool:
    """Whether an org permits intra-org learning capture (never cross-org)."""
    if not org:
        return True
    if "allow_model_learning" in org:
        return bool(org.get("allow_model_learning"))
    return (org.get("plan") or DEFAULT_PLAN).lower() == "free"


def role_at_least(role: Optional[str], minimum: str) -> bool:
    return ROLE_ORDER.get((role or "").lower(), -1) >= ROLE_ORDER.get(minimum.lower(), 99)


def can_assign_role(actor_role: Optional[str], target_role: Optional[str]) -> bool:
    """An actor may only grant or revoke roles strictly below their own.

    Stops an admin from minting owners or peer admins, or removing other admins,
    all of which would let one compromised admin take over the organisation.
    """
    a = ROLE_ORDER.get((actor_role or "").lower(), -1)
    t = ROLE_ORDER.get((target_role or "").lower(), 99)
    return a > t


def find_member(org: dict, user_id: str) -> Optional[Dict[str, Any]]:
    for m in (org or {}).get("members") or []:
        if m.get("user_id") == user_id:
            return m
    return None


def add_member(org: dict, *, user_id: str, email: str = "", role: str = "member") -> dict:
    """Add a seat, enforcing the plan's seat limit."""
    if not user_id:
        raise OrgError("user_id is required")
    if role not in ROLE_ORDER:
        raise OrgError(f"unknown role '{role}'")
    if find_member(org, user_id):
        raise OrgError("already a member")
    seat = entitlement(org, "seats")
    if not seat["allowed"]:
        raise OrgError(seat["reason"] or "seat limit reached")
    out = dict(org)
    members = list(out.get("members") or [])
    members.append({"user_id": user_id, "email": (email or "").lower(), "role": role})
    out["members"] = members
    out["seats_used"] = len(members)
    out["updated_at"] = _now()
    return out


def remove_member(org: dict, user_id: str) -> dict:
    """Remove a seat. The owner cannot be removed — ownership must be transferred."""
    member = find_member(org, user_id)
    if not member:
        raise OrgError("not a member")
    if member.get("role") == "owner":
        raise OrgError("cannot remove the owner; transfer ownership first")
    out = dict(org)
    out["members"] = [m for m in (org.get("members") or []) if m.get("user_id") != user_id]
    out["seats_used"] = len(out["members"])
    out["updated_at"] = _now()
    return out


def change_plan(org: dict, plan: str) -> dict:
    """Downgrade/upgrade. Never deletes data; may leave seats over the new cap."""
    plan_l = (plan or "").lower()
    if plan_l not in PLANS:
        raise OrgError(f"unknown plan '{plan}'")
    out = dict(org)
    out["plan"] = plan_l
    out["updated_at"] = _now()
    return out


def seat_status(org: dict) -> Dict[str, Any]:
    """Seat usage vs the plan cap, for the UI to show honestly."""
    spec = plan_spec(org.get("plan") or DEFAULT_PLAN)
    limit = int(spec.get("seats") or 0)
    used = len((org or {}).get("members") or [])
    return {
        "used": used,
        "limit": limit,
        "unlimited": limit == 0,
        "over_limit": limit > 0 and used > limit,
        "remaining": None if limit == 0 else max(0, limit - used),
    }
