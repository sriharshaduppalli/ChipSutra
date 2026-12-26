"""
ChipSutra LLM provider abstraction.

Supports THREE modes (auto-detected, in priority order):
1. Emergent Universal Key (Emergent-hosted): EMERGENT_LLM_KEY + emergentintegrations
2. Standalone SDKs (paid, best quality): ANTHROPIC_API_KEY and/or OPENAI_API_KEY
3. LOCAL OLLAMA (zero-cost, zero-key, DEFAULT for self-host): OLLAMA_URL
"""
import os
import logging
import asyncio
import json as _json
from typing import AsyncIterator, List, Optional
import httpx

from core.errors import public_error
from core.toolchain import MODEL_DEFAULT, MODEL_FAST
from ollama_auth import ollama_headers, ollama_headers_or_empty

logger = logging.getLogger("chipsutra.llm")


class OllamaBusyError(RuntimeError):
    """The Ollama service returned 429/503 even after short retry backoff."""

# --- Feature detection ---
EMERGENT_LLM_KEY = os.environ.get("EMERGENT_LLM_KEY", "")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", MODEL_DEFAULT)
_TAGS_CACHE: dict = {"at": 0.0, "names": []}
# Product default: ChipSutra-VLSI only. Set SHOW_CLOUD_MODELS=true to expose Claude/GPT in the UI.
SHOW_CLOUD_MODELS = os.environ.get("SHOW_CLOUD_MODELS", "false").lower() in ("1", "true", "yes")


_emergent_ok = False
if EMERGENT_LLM_KEY:
    try:
        from emergentintegrations.llm.chat import LlmChat, UserMessage, TextDelta, StreamDone  # type: ignore
        _emergent_ok = True
    except Exception as e:
        logger.info(f"emergentintegrations not available ({e}); will try other providers")

_anthropic_client = None
if ANTHROPIC_API_KEY:
    try:
        import anthropic  # type: ignore
        _anthropic_client = anthropic.AsyncAnthropic(api_key=ANTHROPIC_API_KEY)
    except Exception as e:
        logger.warning(f"anthropic SDK init failed: {e}")

_openai_client = None
if OPENAI_API_KEY:
    try:
        import openai  # type: ignore
        _openai_client = openai.AsyncOpenAI(api_key=OPENAI_API_KEY)
    except Exception as e:
        logger.warning(f"openai SDK init failed: {e}")


def _ollama_tag_names() -> list:
    """Cached /api/tags list (speeds /health when called twice)."""
    import time

    now = time.time()
    if _TAGS_CACHE["names"] and (now - float(_TAGS_CACHE["at"])) < 30.0:
        return list(_TAGS_CACHE["names"])
    if not OLLAMA_URL:
        return []
    try:
        import requests as _req

        r = _req.get(f"{OLLAMA_URL}/api/tags", timeout=4, headers=ollama_headers_or_empty())
        r.raise_for_status()
        names = [m.get("name", "") for m in r.json().get("models", [])]
        _TAGS_CACHE["at"] = now
        _TAGS_CACHE["names"] = names
        return names
    except Exception:
        return list(_TAGS_CACHE["names"] or [])


def _resolve_product_ollama_tag() -> str:
    """Prefer the default (7B) tag when installed; else OLLAMA_MODEL, then the fast (3B) tag."""
    want = (OLLAMA_MODEL or MODEL_DEFAULT).strip()
    if not OLLAMA_URL:
        return want if "7b" in want or want else MODEL_DEFAULT
    names = _ollama_tag_names()
    for tag in (MODEL_DEFAULT, want, MODEL_FAST):
        if tag and any(n == tag for n in names):
            return tag
    return want or MODEL_DEFAULT


def available_providers() -> dict:
    cloud = SHOW_CLOUD_MODELS
    tag = _resolve_product_ollama_tag() if OLLAMA_URL else (OLLAMA_MODEL or MODEL_DEFAULT)
    return {
        "emergent": _emergent_ok,
        "anthropic": cloud and (_anthropic_client is not None or _emergent_ok),
        "openai": cloud and (_openai_client is not None or _emergent_ok),
        "ollama": bool(OLLAMA_URL),
        "ollama_model": tag if OLLAMA_URL else None,
        "show_cloud_models": cloud,
        "models": {"default": MODEL_DEFAULT, "fast": MODEL_FAST},
        "product_model": {
            "provider": "ollama",
            "model": tag,
            "label": "ChipSutra-VLSI",
        },
    }


def ollama_status() -> dict:
    """Sync probe for /api/health — is the configured model present?"""
    tag = _resolve_product_ollama_tag()
    out = {
        "configured": bool(OLLAMA_URL),
        "model": tag,
        "ready": False,
        "preferred_installed": tag if OLLAMA_URL else None,
    }
    if not OLLAMA_URL:
        return out
    try:
        names = _ollama_tag_names()
        out["ready"] = any(n == tag for n in names) or any(
            n.split(":")[0] == tag.split(":")[0] for n in names
        )
        if any(n == MODEL_DEFAULT for n in names):
            out["preferred_installed"] = MODEL_DEFAULT
            out["model"] = MODEL_DEFAULT
            out["ready"] = True
        elif any(n == MODEL_FAST for n in names):
            out["preferred_installed"] = MODEL_FAST
        if not out["ready"] and names:
            out["installed"] = names[:8]
    except Exception as e:
        out["error"] = public_error(e, "Ollama status")
    nt = ollama_runtime_options()
    if "num_thread" in nt:
        out["num_thread"] = nt["num_thread"]
    else:
        out["num_thread"] = "ollama_default"
    if "num_gpu" in nt:
        out["num_gpu"] = nt["num_gpu"]
    return out


def ollama_num_ctx_for_module(module: str = "") -> int:
    """Week 3: testbench calls stay at 4096 so prefill does not dominate CPU TTFT.

    Other modules keep a larger window (specs, logs). Override with
    OLLAMA_NUM_CTX_TB / OLLAMA_NUM_CTX.
    """
    if (module or "").lower() == "testbench":
        return int(os.environ.get("OLLAMA_NUM_CTX_TB", "4096"))
    raw = (os.environ.get("OLLAMA_NUM_CTX") or "").strip()
    return int(raw) if raw else 8192


def ollama_repeat_penalty() -> float:
    """~1.05: 1.18 punished repeated port names and `@(posedge clk)`."""
    return float(os.environ.get("OLLAMA_REPEAT_PENALTY", "1.05"))


# Post-answer chatter to cut after valid SV (G10).
#
# These MUST be phrases that can only be trailing. A stop string is a literal
# substring match against the token stream, so a *leading* phrase is fatal: the
# 3B starts replies with "Certainly! Below is…", and the old stop list killed
# generation at token 2 — zero output, 100% of the time, for every 3B generate.
# Measured 12 Dec 2026. Never put an opener in this list.
_SAFE_STOPS = (
    "\nHope this helps",
    "\nLet me know if",
    "\nWould you like",
    "\nI hope this",
    "\nFeel free to",
)


def ollama_stop_sequences() -> List[str]:
    """Stop strings that cut trailing prose without killing a leading answer."""
    raw = os.environ.get("OLLAMA_STOP")
    if raw is not None:
        return [s for s in raw.split("\n") if s.strip()]
    return list(_SAFE_STOPS)



def ollama_runtime_options(
    *,
    num_predict: Optional[int] = None,
    extra: Optional[dict] = None,
) -> dict:
    """Ollama /api/chat `options` ChipSutra always wants, plus optional thread/GPU.

    Omit OLLAMA_NUM_THREAD to let Ollama/llama.cpp use all CPU cores (the right
    laptop default). Set it to cap cores so Verilator can share the machine.
    OLLAMA_NUM_GPU=0 forces CPU-only; omit for auto offload.
    """
    opts: dict = {}
    if num_predict is not None:
        opts["num_predict"] = int(num_predict)
    raw_t = (os.environ.get("OLLAMA_NUM_THREAD") or "").strip()
    if raw_t:
        try:
            n = int(raw_t)
            if n > 0:
                opts["num_thread"] = n
        except ValueError:
            pass
    raw_g = os.environ.get("OLLAMA_NUM_GPU")
    if raw_g is not None and str(raw_g).strip() != "":
        try:
            opts["num_gpu"] = int(str(raw_g).strip())
        except ValueError:
            pass
    if extra:
        opts.update({k: v for k, v in extra.items() if v is not None})
    return opts


async def stream_chat(
    provider: str,
    model: str,
    system: str,
    user_text: str,
    session_id: Optional[str] = None,
    *,
    num_predict: Optional[int] = None,
    num_ctx: Optional[int] = None,
    module: str = "",
    cancel_check=None,
    temperature: Optional[float] = None,
) -> AsyncIterator[str]:
    """Yield text deltas from the chosen LLM provider.

    Respect the UI selection:
      - provider=ollama → local ChipSutra-VLSI (never hijack to Emergent/Claude)
      - provider=anthropic|openai → cloud SDKs, or Emergent universal key if set
      - provider=emergent → Emergent only

    cancel_check: optional async callable returning True to abort early
    (used when the HTTP client disconnects mid-stream).
    temperature: Ollama-only override of OLLAMA_TEMPERATURE, so best-of-N
    sampling can draw diverse candidates without changing the default.
    """
    prov = (provider or "ollama").lower().strip()

    async def _cancelled() -> bool:
        if cancel_check is None:
            return False
        try:
            return bool(await cancel_check())
        except Exception:
            return False

    async def _via_emergent(p: str, m: str) -> AsyncIterator[str]:
        chat = LlmChat(
            api_key=EMERGENT_LLM_KEY,
            session_id=session_id or "chipsutra",
            system_message=system,
        ).with_model(p, m)
        async for ev in chat.stream_message(UserMessage(text=user_text)):
            if isinstance(ev, TextDelta):
                yield ev.content
            elif isinstance(ev, StreamDone):
                break

    # ChipSutra-VLSI first when asked (or default) and Ollama is configured.
    if prov in ("ollama", "chipsutra", "chipsutra-vlsi", "") and OLLAMA_URL:
        if num_predict is None:
            num_predict = int(os.environ.get("OLLAMA_NUM_PREDICT", "700"))
        use_model = model if (model or "").strip() else OLLAMA_MODEL
        _msgs = []
        if (system or "").strip():
            _msgs.append({"role": "system", "content": system})
        _msgs.append({"role": "user", "content": user_text})
        payload = {
            "model": use_model or OLLAMA_MODEL,
            "messages": _msgs,
            "stream": True,
            # Keep weights resident between generates (avoids ~30-60s reload of 7B).
            "keep_alive": os.environ.get("OLLAMA_KEEP_ALIVE", "30m"),
            "options": {
                **ollama_runtime_options(num_predict=int(num_predict)),
                "num_ctx": int(num_ctx if num_ctx is not None else ollama_num_ctx_for_module(module)),
                "temperature": float(
                    temperature if temperature is not None else os.environ.get("OLLAMA_TEMPERATURE", "0.08")
                ),
                "repeat_penalty": ollama_repeat_penalty(),
                "top_p": float(os.environ.get("OLLAMA_TOP_P", "0.85")),
                # Cut prose after valid SV (G10). Avoid bare ``` — it can truncate mid-fence.
                # Never include an opener ("Certainly!", "Here is"): a leading match
                # returns an empty answer. See _SAFE_STOPS.
                "stop": ollama_stop_sequences(),
            },
        }
        # Time-box 7B so Generate never hangs 10–15 min; skeleton is the floor.
        ollama_timeout = float(os.environ.get("OLLAMA_HTTP_TIMEOUT", "180"))
        max_429_retries = max(0, int(os.environ.get("OLLAMA_429_RETRIES", "2")))
        async with httpx.AsyncClient(timeout=httpx.Timeout(ollama_timeout, connect=20.0)) as client:
            for attempt in range(max_429_retries + 1):
                async with client.stream(
                    "POST", f"{OLLAMA_URL}/api/chat", json=payload, headers=ollama_headers()
                ) as resp:
                    if resp.status_code in (429, 503):
                        retry_after_raw = (resp.headers.get("retry-after") or "").strip()
                        try:
                            delay = min(10.0, max(0.5, float(retry_after_raw)))
                        except ValueError:
                            delay = min(8.0, 1.5 * (2 ** attempt))
                        if attempt < max_429_retries and not await _cancelled():
                            logger.warning(
                                "Ollama returned %s (attempt %d/%d); retrying in %.1fs",
                                resp.status_code,
                                attempt + 1,
                                max_429_retries + 1,
                                delay,
                            )
                            await asyncio.sleep(delay)
                            continue
                        raise OllamaBusyError(
                            "ChipSutra-VLSI is currently busy serving another request — "
                            "please retry in a moment."
                        )
                    if resp.status_code >= 400:
                        body = (await resp.aread()).decode("utf-8", errors="ignore")[:500]
                        hint = (
                            f"Ollama returned {resp.status_code} for model '{payload['model']}'. "
                            "Run: docker compose up (builds chipsutra-vlsi automatically) or "
                            f"'ollama create {MODEL_FAST} -f modelfiles/Modelfile.3b' from ChipSutra-VLSI-LLM."
                        )
                        raise RuntimeError(f"{hint} Detail: {body or resp.reason_phrase}")
                    async for line in resp.aiter_lines():
                        if await _cancelled():
                            # Close the upstream stream so Ollama stops generating
                            await resp.aclose()
                            return
                        if not line.strip():
                            continue
                        try:
                            obj = _json.loads(line)
                        except Exception:
                            continue
                        if obj.get("done"):
                            break
                        msg = obj.get("message", {})
                        content = msg.get("content", "")
                        if content:
                            yield content
                    return

    # Cloud via Emergent universal key (only when user selected anthropic/openai/emergent)
    if _emergent_ok and prov in ("anthropic", "openai", "emergent"):
        cloud_provider = "openai" if prov == "emergent" and "gpt" in (model or "").lower() else (
            "anthropic" if prov == "emergent" else prov
        )
        async for delta in _via_emergent(cloud_provider if prov == "emergent" else prov, model):
            yield delta
        return

    # Standalone SDKs
    if prov == "anthropic" and _anthropic_client:
        async with _anthropic_client.messages.stream(
            model=model, max_tokens=4096, system=system,
            messages=[{"role": "user", "content": user_text}],
        ) as stream:
            async for chunk in stream.text_stream:
                yield chunk
        return

    if prov == "openai" and _openai_client:
        stream = await _openai_client.chat.completions.create(
            model=model, stream=True,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user_text}],
        )
        async for chunk in stream:
            try:
                delta = chunk.choices[0].delta.content
                if delta:
                    yield delta
            except (IndexError, AttributeError):
                continue
        return

    # Last resort: Emergent only if Ollama missing and key present (legacy hosted demo)
    if _emergent_ok and not OLLAMA_URL:
        async for delta in _via_emergent(
            "anthropic" if "claude" in (model or "").lower() else "openai",
            model or "claude-sonnet-4-5-20250929",
        ):
            yield delta
        return

    # Requested cloud provider is not configured — fall through to local
    # ChipSutra-VLSI rather than failing when Ollama is available.
    if OLLAMA_URL:
        async for delta in stream_chat(
            "ollama",
            "",
            system,
            user_text,
            session_id,
            num_predict=num_predict,
            num_ctx=num_ctx,
            module=module,
            cancel_check=cancel_check,
        ):
            yield delta
        return

    raise RuntimeError(
        f"No LLM provider configured for '{provider}'. Set OLLAMA_URL for ChipSutra-VLSI, "
        "or ANTHROPIC_API_KEY / OPENAI_API_KEY / EMERGENT_LLM_KEY (with SHOW_CLOUD_MODELS=true)."
    )

