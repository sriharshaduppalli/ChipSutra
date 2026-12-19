"""Zero-cost authentication hardening, OAuth CSRF state, trusted-proxy IP, and CI API keys.

Uses Python stdlib (`hashlib`, `hmac`, `ipaddress`, `secrets`, `smtplib`) only — zero
paid external dependencies.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import secrets
import smtplib
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.timeutil import now_iso

logger = logging.getLogger("chipsutra.auth_security")

API_KEY_PREFIX = "cs_key_"
VALID_API_SCOPES = frozenset({"read", "generate", "simulate", "signoff", "ci"})
DEFAULT_API_SCOPES = ("read", "generate", "simulate", "ci")

DEFAULT_TRUSTED_PROXIES = (
    "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
)


# ---------------------------------------------------------------------------
# Constant-time token hashing & ephemeral tokens (reset / email-verify / OAuth code)
# ---------------------------------------------------------------------------
def hash_secret_token(raw: str) -> str:
    """SHA-256 hex digest of a secret token so plaintext tokens never hit MongoDB."""
    return hashlib.sha256((raw or "").encode("utf-8")).hexdigest()


def mint_ephemeral_token(*, ttl_minutes: int = 30, nbytes: int = 32) -> Dict[str, str]:
    """Create a raw URL-safe token + its stored SHA-256 hash + UTC expiry."""
    raw = secrets.token_urlsafe(nbytes)
    exp = datetime.now(timezone.utc) + timedelta(minutes=max(1, int(ttl_minutes)))
    return {
        "raw": raw,
        "token_hash": hash_secret_token(raw),
        "expires_at": exp.isoformat(),
    }


def token_hash_valid(
    *,
    stored_hash: Optional[str],
    stored_expires_at: Optional[str],
    provided_raw: str,
    now: Optional[datetime] = None,
) -> bool:
    """Constant-time hash match + UTC expiration check."""
    if not stored_hash or not provided_raw:
        return False
    candidate_hash = hash_secret_token(provided_raw.strip())
    if not hmac.compare_digest(stored_hash, candidate_hash):
        return False
    if stored_expires_at:
        try:
            exp = datetime.fromisoformat(stored_expires_at.replace("Z", "+00:00"))
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            ref = now or datetime.now(timezone.utc)
            if ref > exp:
                return False
        except ValueError:
            return False
    return True


# ---------------------------------------------------------------------------
# Stateless HMAC-signed OAuth `state` (CSRF protection)
# ---------------------------------------------------------------------------
def create_oauth_state(secret: str, *, ttl_seconds: int = 600, now_ts: Optional[int] = None) -> str:
    """Return `<exp_unix>.<nonce>.<hmac_hex>` signed with `secret`."""
    ts = int(now_ts if now_ts is not None else time.time()) + max(60, int(ttl_seconds))
    nonce = secrets.token_urlsafe(16)
    payload = f"{ts}.{nonce}"
    sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_oauth_state(
    state: Optional[str],
    secret: str,
    *,
    now_ts: Optional[int] = None,
) -> bool:
    """Verify HMAC signature and expiry on an OAuth `state` parameter."""
    if not state or not secret:
        return False
    parts = state.strip().split(".")
    if len(parts) != 3:
        return False
    exp_s, nonce, given_sig = parts
    if not nonce or not given_sig:
        return False
    try:
        exp = int(exp_s)
    except ValueError:
        return False
    payload = f"{exp}.{nonce}"
    expected_sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_sig, given_sig):
        return False
    ref = int(now_ts if now_ts is not None else time.time())
    return ref <= exp


# ---------------------------------------------------------------------------
# Trusted-proxy client IP extraction (prevents X-Forwarded-For spoofing)
# ---------------------------------------------------------------------------
def _parse_networks(raw: str) -> List[ipaddress._BaseNetwork]:
    val = (raw or "").strip()
    if not val or val.lower() in ("none", "off", "false", "0"):
        return []
    nets: List[ipaddress._BaseNetwork] = []
    for item in val.split(","):
        s = item.strip()
        if not s:
            continue
        try:
            nets.append(ipaddress.ip_network(s, strict=False))
        except ValueError:
            continue
    return nets


def _ip_in_networks(host: str, nets: Sequence[ipaddress._BaseNetwork]) -> bool:
    try:
        addr = ipaddress.ip_address(host.strip())
    except ValueError:
        return False
    return any(addr in n for n in nets)


def extract_client_ip(
    *,
    peer_host: Optional[str],
    x_forwarded_for: Optional[str],
    trusted_cidrs_raw: Optional[str] = None,
) -> str:
    """Resolve the real client IP without trusting spoofed `X-Forwarded-For` headers.

    1. If `peer_host` is NOT a trusted reverse proxy, ignore `X-Forwarded-For` completely.
    2. If `peer_host` IS a trusted reverse proxy and `X-Forwarded-For` is present, walk
       hops right-to-left and return the right-most valid IP that is not itself a trusted
       proxy (defeating left-appended client spoofing like `X-Forwarded-For: 1.1.1.1`).
    """
    peer = (peer_host or "").strip() or "unknown"
    cidrs = (
        trusted_cidrs_raw
        if trusted_cidrs_raw is not None
        else os.environ.get("CHIPSUTRA_TRUSTED_PROXIES", DEFAULT_TRUSTED_PROXIES)
    )
    nets = _parse_networks(cidrs)
    if not nets or not _ip_in_networks(peer, nets):
        return peer

    xff = (x_forwarded_for or "").strip()
    if not xff:
        return peer

    hops = [h.strip() for h in xff.split(",") if h.strip()]
    for hop in reversed(hops):
        try:
            ipaddress.ip_address(hop)
        except ValueError:
            continue
        if not _ip_in_networks(hop, nets):
            return hop
    # All hops were internal proxies; return left-most valid IP or peer.
    for hop in hops:
        try:
            ipaddress.ip_address(hop)
            return hop
        except ValueError:
            continue
    return peer


# ---------------------------------------------------------------------------
# Scoped CI / Automation API Keys (`cs_key_...`)
# ---------------------------------------------------------------------------
def is_api_key_token(token: Optional[str]) -> bool:
    return bool(token and token.strip().startswith(API_KEY_PREFIX))


def mint_api_key(
    *,
    name: str,
    owner_id: str,
    org_id: Optional[str] = None,
    project_id: Optional[str] = None,
    scopes: Optional[Sequence[str]] = None,
    expires_days: Optional[int] = 90,
) -> Tuple[str, Dict[str, Any]]:
    """Mint a `cs_key_<secret>` and its safe MongoDB document (stores SHA-256 only)."""
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("API key name is required")
    if not owner_id:
        raise ValueError("owner_id is required")

    chosen = [s.strip().lower() for s in (scopes or DEFAULT_API_SCOPES) if s and s.strip()]
    invalid = [s for s in chosen if s not in VALID_API_SCOPES]
    if invalid:
        raise ValueError(f"Unsupported API key scope(s): {', '.join(invalid)}")
    if not chosen:
        raise ValueError("At least one scope is required")

    raw_secret = secrets.token_hex(24)
    raw_key = f"{API_KEY_PREFIX}{raw_secret}"
    kid = str(uuid.uuid4())
    expires_at: Optional[str] = None
    if expires_days is not None and int(expires_days) > 0:
        expires_at = (
            datetime.now(timezone.utc) + timedelta(days=min(365, int(expires_days)))
        ).isoformat()

    doc: Dict[str, Any] = {
        "id": kid,
        "name": clean_name[:80],
        "owner_id": owner_id,
        "org_id": (org_id or "").strip() or None,
        "project_id": (project_id or "").strip() or None,
        "scopes": sorted(set(chosen)),
        "key_prefix": raw_key[:15],
        "key_hash": hash_secret_token(raw_key),
        "revoked": False,
        "expires_at": expires_at,
        "last_used_at": None,
        "created_at": now_iso(),
    }
    return raw_key, doc


def validate_api_key_doc(
    doc: Optional[Dict[str, Any]],
    *,
    required_scope: Optional[str] = None,
    project_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Tuple[bool, str]:
    """Validate revocation, expiry, scope, and optional project pin on a key doc."""
    if not doc:
        return False, "Invalid API key"
    if doc.get("revoked"):
        return False, "API key has been revoked"
    exp_s = doc.get("expires_at")
    if exp_s:
        try:
            exp = datetime.fromisoformat(str(exp_s).replace("Z", "+00:00"))
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if (now or datetime.now(timezone.utc)) > exp:
                return False, "API key has expired"
        except ValueError:
            return False, "Malformed API key expiry"
    if required_scope and required_scope not in set(doc.get("scopes") or []):
        return False, f"API key missing required scope '{required_scope}'"
    pinned_proj = doc.get("project_id")
    if pinned_proj and project_id and pinned_proj != project_id:
        return False, "API key is restricted to a different project"
    return True, ""


# Scopes that allow state-changing requests. `read` alone is strictly read-only.
API_KEY_WRITE_SCOPES = frozenset({"generate", "simulate", "signoff", "ci"})
# Areas an automation key must never reach: identity, key management, tenancy and
# billing-adjacent surfaces. A leaked CI key must not be able to mint more keys,
# change membership or touch another user's account.
API_KEY_FORBIDDEN_AREAS = frozenset({
    "api-keys", "orgs", "workspaces", "users", "notifications",
    "waitlist", "contact", "telemetry",
})
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def api_key_request_allowed(
    key: Optional[Dict[str, Any]], method: str, path: str
) -> Tuple[bool, str]:
    """Decide whether a scoped API key may make this HTTP request.

    Pure function so it can be tested without a server. `key` is the `_api_key`
    dict attached to the user (scopes, project_id). `path` may include the `/api`
    prefix.
    """
    if not key:
        return True, ""
    scopes = set(key.get("scopes") or [])
    segs = [s for s in (path or "").split("?")[0].split("/") if s]
    if segs and segs[0] == "api":
        segs = segs[1:]
    area = segs[0] if segs else ""
    verb = (method or "GET").upper()

    if area == "auth":
        # A key may identify itself, nothing else (no login, logout, password, verify).
        if verb == "GET" and segs[1:] == ["me"]:
            return True, ""
        return False, "API keys cannot use account endpoints"
    if area in API_KEY_FORBIDDEN_AREAS:
        return False, f"API keys cannot access '/{area}'"

    pinned = key.get("project_id")
    if pinned and area == "projects" and len(segs) > 1 and segs[1] != pinned:
        return False, "API key is restricted to a different project"

    if verb in _SAFE_METHODS:
        return True, ""
    if not (scopes & API_KEY_WRITE_SCOPES):
        return False, "API key is read-only (add a generate/simulate/ci scope to make changes)"
    if "signoff" in segs and "signoff" not in scopes:
        return False, "API key missing required scope 'signoff'"
    return True, ""


# ---------------------------------------------------------------------------
# Billing webhook HMAC check ($0 provider-neutral verification)
# ---------------------------------------------------------------------------
def verify_billing_signature(
    raw_body: bytes,
    signature_header: Optional[str],
    secret: Optional[str] = None,
) -> bool:
    """Verify `X-Billing-Signature: sha256=<hex>` against `CHIPSUTRA_BILLING_WEBHOOK_SECRET`."""
    sec = (secret if secret is not None else os.environ.get("CHIPSUTRA_BILLING_WEBHOOK_SECRET", "")).strip()
    sig = (signature_header or "").strip()
    if not sec or not sig:
        return False
    if sig.startswith("sha256="):
        sig = sig[7:].strip()
    expected = hmac.new(sec.encode("utf-8"), raw_body or b"", hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


# ---------------------------------------------------------------------------
# Optional zero-cost stdlib SMTP mailer
# ---------------------------------------------------------------------------
def send_transactional_email(
    *,
    to_email: str,
    subject: str,
    body_text: str,
) -> Dict[str, Any]:
    """Send plain-text email via stdlib `smtplib` when `SMTP_HOST` is configured."""
    host = (os.environ.get("SMTP_HOST") or "").strip()
    if not host:
        return {"sent": False, "transport": "none", "reason": "SMTP_HOST not configured"}

    port = int(os.environ.get("SMTP_PORT", "587"))
    user = (os.environ.get("SMTP_USER") or "").strip()
    password = os.environ.get("SMTP_PASS") or ""
    sender = (os.environ.get("SMTP_FROM") or user or "noreply@chipsutra.org").strip()
    use_tls = os.environ.get("SMTP_STARTTLS", "true").lower() not in ("0", "false", "no")

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body_text)

    try:
        with smtplib.SMTP(host, port, timeout=10) as smtp:
            if use_tls:
                smtp.starttls()
            if user and password:
                smtp.login(user, password)
            smtp.send_message(msg)
        return {"sent": True, "transport": "smtp"}
    except Exception as exc:
        logger.warning("SMTP send failed for %s: %s", to_email, exc)
        return {"sent": False, "transport": "smtp", "reason": str(exc)[:200]}
