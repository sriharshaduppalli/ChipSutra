"""Who may create an account.

A deployment that runs uploaded RTL without a per-user sandbox must not accept
strangers. CHIPSUTRA_SIGNUP_ALLOWLIST closes self-service sign-up to listed
addresses (`alice@example.com`) and domains (`@example.com`). Unset or blank
leaves sign-up open, which is the self-hosted default. Existing users can always
sign in; the list only gates account creation.
"""
from __future__ import annotations

import os
from typing import FrozenSet, Tuple

SIGNUP_ALLOWLIST_ENV = "CHIPSUTRA_SIGNUP_ALLOWLIST"
SIGNUP_CLOSED_MESSAGE = "Sign-up is restricted on this deployment. Ask an administrator for access."


def _parse(raw: str) -> Tuple[FrozenSet[str], FrozenSet[str]]:
    emails, domains = set(), set()
    for item in (raw or "").replace(";", ",").split(","):
        entry = item.strip().lower()
        if not entry:
            continue
        if entry.startswith("@"):
            if len(entry) > 1:
                domains.add(entry[1:])
        elif "@" in entry:
            emails.add(entry)
    return frozenset(emails), frozenset(domains)


def signup_restricted() -> bool:
    emails, domains = _parse(os.environ.get(SIGNUP_ALLOWLIST_ENV, ""))
    return bool(emails or domains)


def signup_allowed(email: str) -> bool:
    """True when `email` may create an account under the current allowlist."""
    emails, domains = _parse(os.environ.get(SIGNUP_ALLOWLIST_ENV, ""))
    if not emails and not domains:
        return True
    addr = (email or "").strip().lower()
    if addr.count("@") != 1:
        return False
    return addr in emails or addr.rsplit("@", 1)[1] in domains
