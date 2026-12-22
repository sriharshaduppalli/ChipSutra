"""Identity-token auth for a private Cloud Run Ollama service."""
import asyncio
import base64
import json
import time

import httpx
import pytest

import llm_provider
import ollama_auth
from ollama_auth import OllamaAuthError, ollama_headers, ollama_headers_or_empty

URL = "https://chipsutra-llm-abc-uc.a.run.app"


def _jwt(exp: float) -> str:
    def seg(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    return f"{seg({'alg': 'RS256'})}.{seg({'exp': int(exp), 'aud': URL})}.sig"


class _Resp:
    def __init__(self, body: str):
        self._body = body.encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for var in ("OLLAMA_AUTH", "OLLAMA_AUDIENCE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OLLAMA_URL", URL)
    ollama_auth._reset_cache_for_tests()
    yield
    ollama_auth._reset_cache_for_tests()


def _metadata(monkeypatch, tokens):
    calls = []

    def fake_urlopen(req, timeout):
        calls.append((req.full_url, dict(req.header_items())))
        return _Resp(tokens[min(len(calls), len(tokens)) - 1])

    monkeypatch.setattr(ollama_auth.urllib.request, "urlopen", fake_urlopen)
    return calls


def test_default_sends_no_credential(monkeypatch):
    calls = _metadata(monkeypatch, [_jwt(time.time() + 3600)])
    for mode in (None, "", "none", "off"):
        if mode is None:
            monkeypatch.delenv("OLLAMA_AUTH", raising=False)
        else:
            monkeypatch.setenv("OLLAMA_AUTH", mode)
        assert ollama_headers() == {}
    assert calls == []


def test_fetches_token_for_service_audience_and_caches(monkeypatch):
    monkeypatch.setenv("OLLAMA_AUTH", "gcp_id_token")
    tok = _jwt(time.time() + 3600)
    calls = _metadata(monkeypatch, [tok])
    assert ollama_headers() == {"Authorization": f"Bearer {tok}"}
    assert ollama_headers() == {"Authorization": f"Bearer {tok}"}
    assert len(calls) == 1
    url, headers = calls[0]
    assert url.startswith(ollama_auth.METADATA_IDENTITY_URL)
    assert "audience=https%3A%2F%2Fchipsutra-llm-abc-uc.a.run.app" in url
    assert headers.get("Metadata-flavor") == "Google"


def test_refreshes_near_expiry_and_on_audience_change(monkeypatch):
    monkeypatch.setenv("OLLAMA_AUTH", "gcp_id_token")
    near = _jwt(time.time() + ollama_auth.REFRESH_MARGIN_S - 10)
    fresh = _jwt(time.time() + 3600)
    other = _jwt(time.time() + 3600) + "x"
    calls = _metadata(monkeypatch, [near, fresh, other])
    ollama_headers()
    assert ollama_headers()["Authorization"].endswith(fresh)
    monkeypatch.setenv("OLLAMA_AUDIENCE", "https://other.example")
    ollama_headers()
    assert len(calls) == 3 and "other.example" in calls[2][0]


def test_failures_are_explicit(monkeypatch):
    monkeypatch.setenv("OLLAMA_AUTH", "gcp_id_token")

    def boom(req, timeout):
        raise OSError("no metadata server")

    monkeypatch.setattr(ollama_auth.urllib.request, "urlopen", boom)
    with pytest.raises(OllamaAuthError, match="identity token"):
        ollama_headers()
    assert ollama_headers_or_empty() == {}

    _metadata(monkeypatch, ["not-a-jwt"])
    with pytest.raises(OllamaAuthError, match="no identity token"):
        ollama_headers()

    monkeypatch.setenv("OLLAMA_AUTH", "basic")
    with pytest.raises(OllamaAuthError, match="unknown OLLAMA_AUTH"):
        ollama_headers()

    monkeypatch.setenv("OLLAMA_AUTH", "gcp_id_token")
    monkeypatch.setenv("OLLAMA_URL", "")
    with pytest.raises(OllamaAuthError, match="needs OLLAMA_URL"):
        ollama_headers()


def test_chat_stream_sends_the_token(monkeypatch):
    monkeypatch.setenv("OLLAMA_AUTH", "gcp_id_token")
    tok = _jwt(time.time() + 3600)
    _metadata(monkeypatch, [tok])
    seen = {}

    def handler(request: httpx.Request):
        seen["auth"] = request.headers.get("authorization")
        body = json.dumps({"message": {"content": "ok"}, "done": False}) + "\n" + json.dumps({"done": True}) + "\n"
        return httpx.Response(200, text=body)

    real_client = httpx.AsyncClient

    def client_factory(*a, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real_client(*a, **kw)

    monkeypatch.setattr(llm_provider.httpx, "AsyncClient", client_factory)
    monkeypatch.setattr(llm_provider, "OLLAMA_URL", URL)

    async def run():
        out = []
        async for d in llm_provider.stream_chat("ollama", "chipsutra-vlsi:3b", "s", "u", num_predict=8, num_ctx=512):
            out.append(d)
        return out

    assert "".join(asyncio.run(run())) == "ok"
    assert seen["auth"] == f"Bearer {tok}"
