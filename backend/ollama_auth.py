"""Request headers for reaching Ollama.

Self-hosted Ollama needs none. On Google Cloud the model runs as a private Cloud
Run service, which only accepts callers presenting a Google-signed identity token
for that service. OLLAMA_AUTH=gcp_id_token fetches one from the metadata server
of the calling Cloud Run service (its own service account, no key file) and
caches it until shortly before it expires.

OLLAMA_AUTH       ""/none (default) | gcp_id_token
OLLAMA_AUDIENCE   token audience; defaults to OLLAMA_URL (the Cloud Run service URL)
"""
from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
import urllib.parse
import urllib.request
from typing import Dict, Optional

logger = logging.getLogger("chipsutra.llm")

METADATA_IDENTITY_URL = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity"
)
REFRESH_MARGIN_S = 300.0
FALLBACK_LIFETIME_S = 1800.0

_lock = threading.Lock()
_cache: Dict[str, object] = {"audience": None, "token": None, "expires_at": 0.0}


class OllamaAuthError(RuntimeError):
    """The configured Ollama auth could not produce a credential."""


def auth_mode() -> str:
    return (os.environ.get("OLLAMA_AUTH") or "").strip().lower()


def _audience() -> str:
    explicit = (os.environ.get("OLLAMA_AUDIENCE") or "").strip()
    return explicit or (os.environ.get("OLLAMA_URL") or "").strip().rstrip("/")


def _token_expiry(token: str) -> float:
    """`exp` from the JWT payload; the signature is the receiving service's concern."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        exp = json.loads(base64.urlsafe_b64decode(payload.encode("ascii"))).get("exp")
        return float(exp)
    except Exception:
        return time.time() + FALLBACK_LIFETIME_S


def _fetch_id_token(audience: str, timeout_s: float) -> str:
    query = urllib.parse.urlencode({"audience": audience, "format": "full"})
    req = urllib.request.Request(f"{METADATA_IDENTITY_URL}?{query}", headers={"Metadata-Flavor": "Google"})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - fixed metadata host
        token = resp.read().decode("ascii").strip()
    if token.count(".") != 2:
        raise OllamaAuthError("metadata server returned no identity token")
    return token


def ollama_headers(*, timeout_s: float = 5.0) -> Dict[str, str]:
    """Headers for an Ollama request. Raises OllamaAuthError when configured auth fails."""
    mode = auth_mode()
    if mode in ("", "none", "off", "0", "false"):
        return {}
    if mode != "gcp_id_token":
        raise OllamaAuthError(f"unknown OLLAMA_AUTH mode '{mode}'")
    audience = _audience()
    if not audience:
        raise OllamaAuthError("OLLAMA_AUTH=gcp_id_token needs OLLAMA_URL or OLLAMA_AUDIENCE")
    with _lock:
        now = time.time()
        token: Optional[str] = _cache["token"]  # type: ignore[assignment]
        if token and _cache["audience"] == audience and now < float(_cache["expires_at"]) - REFRESH_MARGIN_S:
            return {"Authorization": f"Bearer {token}"}
        try:
            token = _fetch_id_token(audience, timeout_s)
        except OllamaAuthError:
            raise
        except Exception as exc:
            raise OllamaAuthError(f"could not fetch an identity token for Ollama: {type(exc).__name__}") from exc
        _cache.update(audience=audience, token=token, expires_at=_token_expiry(token))
        return {"Authorization": f"Bearer {token}"}


def ollama_headers_or_empty() -> Dict[str, str]:
    """For best-effort probes (model list, health): log and continue without a credential."""
    try:
        return ollama_headers()
    except OllamaAuthError as exc:
        logger.warning("Ollama auth unavailable: %s", exc)
        return {}


def _reset_cache_for_tests() -> None:
    with _lock:
        _cache.update(audience=None, token=None, expires_at=0.0)
