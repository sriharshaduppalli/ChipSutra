"""The repo secret guard must catch real-looking credentials and ignore placeholders."""
from __future__ import annotations

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "check_secrets", Path(__file__).resolve().parents[2] / "scripts" / "check_secrets.py"
)
check_secrets = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check_secrets)

# Assembled at runtime so this file itself never contains a credential-shaped literal.
_AWS = "AKIA" + "Q" * 16
_GH = "ghp_" + "a1B2" * 9
_ANT = "sk-ant-" + "x9" * 15
_KEY = "-----BEGIN " + "RSA PRIVATE KEY-----"
_URI = "mongodb+srv://" + "svc_app" + ":" + "Zq8!vT2mR" + "@cluster0.ab12c.mongodb.net/db"


def _scan(files: dict) -> list:
    return check_secrets.find_violations(list(files), read=lambda p: files[p])


def test_catches_real_looking_credentials():
    hits = _scan({
        "a.py": f'KEY = "{_AWS}"',
        "b.md": f"token {_GH}",
        "c.env.example": f"ANTHROPIC_API_KEY={_ANT}",
        "d.txt": _KEY,
        "e.yml": f"MONGO_URL={_URI}",
    })
    joined = "\n".join(hits)
    for label in ("AWS access key", "GitHub token", "Anthropic key", "private key", "DB URI with password"):
        assert label in joined, label
    # Values are never echoed back into CI logs.
    assert "Zq8!vT2mR" not in joined and _AWS not in joined


def test_placeholders_are_allowed():
    assert _scan({
        "docs/x.md": "mongodb+srv://<db_user>:<db_password>@cluster0.xxxxx.mongodb.net/db",
        "y.yml": "MONGO_URL=mongodb://user:pass@localhost:27017",
        "z.sh": "mongodb://${MONGO_USER}:${MONGO_PASSWORD}@mongo:27017",
        "w.md": "Set ANTHROPIC_API_KEY=sk-ant-... in backend/.env",
    }) == []


def test_key_and_env_files_are_refused_by_name():
    names = {
        "backend/.env": "", "deploy/.env.prod": "", "certs/server.key": "", "id_rsa": "",
        "gcp/service-account-prod.json": "", "memory/test_credentials.md": "",
    }
    assert len(_scan(names)) == len(names)
    assert _scan({"backend/.env.example": "", "backend/.env.production.example": ""}) == []
