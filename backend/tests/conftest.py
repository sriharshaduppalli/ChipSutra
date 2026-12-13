"""Shared pytest configuration for backend tests.

Live-server tests (``backend_test.py`` and ``test_iteration_*.py``) drive a
running API over HTTP. They are collected only when ``REACT_APP_BACKEND_URL``
is set; a plain ``pytest`` run must stay green on a laptop with no server.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

LIVE_SERVER_FILES = (
    "backend_test.py",
    "test_iteration_2.py",
    "test_iteration_3.py",
    "test_iteration_4.py",
    "test_iteration_5.py",
)

_LIVE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or "").strip()


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "live: needs a running ChipSutra API (set REACT_APP_BACKEND_URL)",
    )


def pytest_ignore_collect(collection_path, config):
    if _LIVE_URL:
        return None
    return Path(str(collection_path)).name in LIVE_SERVER_FILES


def _server_reachable(url: str) -> bool:
    try:
        import requests

        return requests.get(f"{url.rstrip('/')}/api/health", timeout=5).status_code == 200
    except Exception:
        return False


def pytest_collection_modifyitems(config, items):
    live_items = [it for it in items if Path(str(it.fspath)).name in LIVE_SERVER_FILES]
    if not live_items:
        return
    for it in live_items:
        it.add_marker(pytest.mark.live)
    # Explicit paths on the command line bypass pytest_ignore_collect.
    if not _LIVE_URL:
        skip = pytest.mark.skip(reason="live test: set REACT_APP_BACKEND_URL to a running API")
    elif not _server_reachable(_LIVE_URL):
        skip = pytest.mark.skip(reason=f"live backend not reachable at {_LIVE_URL}")
    else:
        return
    for it in live_items:
        it.add_marker(skip)
