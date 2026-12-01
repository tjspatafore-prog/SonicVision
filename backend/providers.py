"""Provider layer: one place for every AI vendor the app talks to.

- Keys come from backend/.env. Model IDs are ALSO env-configurable so a vendor retiring a
  model never requires a code change (just edit .env and restart).
- HTTP vendors without an SDK we depend on (Deepgram, xAI images, Anthropic) are called via
  httpx. OpenAI + Gemini use their official SDKs (already in requirements).
- Nothing here ever returns or logs a raw API key.
"""
from __future__ import annotations

import asyncio
import base64
from contextlib import contextmanager
from contextvars import ContextVar, Token
import hashlib
import io
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger("sonicvision.providers")

_ENV_TO_PROVIDER: Dict[str, str] = {
    "GOOGLE_AI_API_KEY": "google",
    "OPENAI_API_KEY": "openai",
    "ANTHROPIC_API_KEY": "anthropic",
    "XAI_API_KEY": "xai",
    "DEEPGRAM_API_KEY": "deepgram",
}

_request_api_keys: ContextVar[Optional[Dict[str, str]]] = ContextVar(
    "request_api_keys", default=None
)


def set_request_keys(keys: Optional[Dict[str, str]]) -> Token:
    return _request_api_keys.set(dict(keys) if keys else None)


def reset_request_keys(token: Token) -> None:
    _request_api_keys.reset(token)


@contextmanager
def use_keys(keys: Optional[Dict[str, str]]):
    tok = set_request_keys(keys)
    try:
        yield
    finally:
        reset_request_keys(tok)


def _env(name: str, default: str = "") -> str:
    provider = _ENV_TO_PROVIDER.get(name)
    if provider:
        ctx_keys = _request_api_keys.get()
        if ctx_keys:
            user_val = (ctx_keys.get(provider) or "").strip()
            if user_val:
                return user_val
    return (os.environ.get(name) or default).strip()


MODEL_ALIASES: Dict[str, str] = {
    # Google Gemini
    "gemini-3.1-pro": "gemini-3.1-pro-preview",
    "gemini-3.8-flash-high": "gemini-3.8-flash",
    "gemini-3.8-flash-image": "gemini-3.1-flash-image",
    # Anthropic Claude
    "claude-opus-5-5": "claude-3-opus-latest",
    "claude-sonnet-5-5": "claude-3-5-sonnet-latest",
    "claude-opus-5": "claude-3-opus-latest",
    # OpenAI
    "gpt-6.1-sol": "gpt-4o",
    "openai-6.1-sol": "gpt-4o",
    "gpt-image-2.5-flare": "gpt-image-1-mini",
    # xAI Grok
    "grok-4.6": "grok-2-latest",
    "grok-4": "grok-2-latest",
}


def resolve_model(raw_name: str, fallback: str) -> str:
    name = (raw_name or "").strip()
    if not name:
        return fallback
    return MODEL_ALIASES.get(name, name)


# ---------- Model IDs (override any of these in backend/.env) ----------
def models() -> Dict[str, str]:
    return {
        # Lyrics text + visual concept (Gemini reads sung lyrics very well)
        "gemini_transcribe": resolve_model(_env("GEMINI_TRANSCRIBE_MODEL", "gemini-2.5-pro"), "gemini-2.5-pro"),
        # Acoustic word timestamps
        "deepgram": _env("DEEPGRAM_MODEL", "nova-3"),
        "whisper": _env("WHISPER_MODEL", "whisper-1"),
        # "Art director" prompt writers
        "claude_text": resolve_model(_env("CLAUDE_TEXT_MODEL", "claude-sonnet-4-5"), "claude-sonnet-4-5"),
        "openai_text": resolve_model(_env("OPENAI_TEXT_MODEL", "gpt-4o-mini"), "gpt-4o-mini"),
        "gemini_text": resolve_model(_env("GEMINI_TEXT_MODEL", "gemini-2.5-flash"), "gemini-2.5-flash"),
        "grok_text": resolve_model(_env("GROK_TEXT_MODEL", "grok-3-mini"), "grok-3-mini"),
        # Image generators
        "grok_image": resolve_model(_env("GROK_IMAGE_MODEL", "grok-imagine-image"), "grok-imagine-image"),
        "gemini_image": resolve_model(_env("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image"), "gemini-2.5-flash-image"),
        "openai_image": resolve_model(_env("OPENAI_IMAGE_MODEL", "gpt-image-1-mini"), "gpt-image-1-mini"),
    }


def keys_present() -> Dict[str, bool]:
    return {
        "google": bool(_env("GOOGLE_AI_API_KEY")),
        "openai": bool(_env("OPENAI_API_KEY")),
        "anthropic": bool(_env("ANTHROPIC_API_KEY")),
        "xai": bool(_env("XAI_API_KEY")),
        "deepgram": bool(_env("DEEPGRAM_API_KEY")),
    }


def key_sources() -> Dict[str, str]:
    """Return 'account' | 'server' | 'none' for each provider in the current request context."""
    ctx_keys = _request_api_keys.get() or {}
    sources: Dict[str, str] = {}
    for env_name, provider in _ENV_TO_PROVIDER.items():
        if (ctx_keys.get(provider) or "").strip():
            sources[provider] = "account"
        elif (os.environ.get(env_name) or "").strip():
            sources[provider] = "server"
        else:
            sources[provider] = "none"
    return sources


# Rough per-image prices (USD) used ONLY for the UI cost estimate.
IMAGE_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "grok": {"label": "Grok Imagine", "key": "xai", "price": {"low": 0.04, "medium": 0.06, "high": 0.06}},
    "gemini": {"label": "Nano Banana 2 (Gemini)", "key": "google", "price": {"low": 0.045, "medium": 0.045, "high": 0.045}},
    "openai": {"label": "OpenAI GPT Image", "key": "openai", "price": {"low": 0.006, "medium": 0.015, "high": 0.052}},
}

PROMPT_PROVIDERS: Dict[str, Dict[str, str]] = {
    "claude": {"label": "Claude", "key": "anthropic"},
    "openai": {"label": "ChatGPT", "key": "openai"},
    "gemini": {"label": "Gemini", "key": "google"},
    "grok": {"label": "Grok", "key": "xai"},
    "none": {"label": "Template (no LLM)", "key": ""},
}

TIMING_PROVIDERS: Dict[str, Dict[str, str]] = {
    "deepgram": {"label": "Deepgram Nova-3", "key": "deepgram"},
    "whisper": {"label": "OpenAI Whisper", "key": "openai"},
    "gemini": {"label": "Gemini only", "key": "google"},
}


def _available(table: Dict[str, Dict[str, Any]], name: str) -> bool:
    k = table.get(name, {}).get("key", None)
    if k is None:
        return False
    return k == "" or keys_present().get(k, False)


def default_image_provider() -> str:
    pref = _env("DEFAULT_IMAGE_PROVIDER", "grok")
    for name in [pref, "grok", "gemini", "openai"]:
        if name in IMAGE_PROVIDERS and _available(IMAGE_PROVIDERS, name):
            return name
    return pref


def default_prompt_provider() -> str:
    pref = _env("DEFAULT_PROMPT_PROVIDER", "claude")
    for name in [pref, "claude", "openai", "gemini", "grok"]:
        if name in PROMPT_PROVIDERS and _available(PROMPT_PROVIDERS, name):
            return name
    return "none"


def default_timing_provider() -> str:
    pref = _env("DEFAULT_TIMING_PROVIDER", "deepgram")
    for name in [pref, "deepgram", "whisper", "gemini"]:
        if name in TIMING_PROVIDERS and _available(TIMING_PROVIDERS, name):
            return name
    return "gemini"


def resolve(table: Dict[str, Dict[str, Any]], requested: Optional[str], fallback: str) -> str:
    """Return `requested` if its key is configured, else the fallback."""
    if requested and requested in table and _available(table, requested):
        return requested
    return fallback


def status() -> Dict[str, Any]:
    """Safe-to-expose provider status for the frontend (no secrets)."""
    def table_view(table):
        return [
            {"name": n, "label": v["label"], "available": _available(table, n),
             **({"price": v["price"]} if "price" in v else {})}
            for n, v in table.items()
        ]
    return {
        "keys": keys_present(),
        "sources": key_sources(),
        "models": models(),
        "image_providers": table_view(IMAGE_PROVIDERS),
        "prompt_providers": table_view(PROMPT_PROVIDERS),
        "timing_providers": table_view(TIMING_PROVIDERS),
        "defaults": {
            "image_provider": default_image_provider(),
            "prompt_provider": default_prompt_provider(),
            "timing_provider": default_timing_provider(),
        },
    }


# ---------- Bounded per-key client cache (safe across concurrent users) ----------
_client_cache: Dict[tuple[str, str], Any] = {}
_MAX_CACHED_CLIENTS = 32


def _cache_get_or_create(vendor: str, key: str, factory):
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    cache_key = (vendor, digest)
    if cache_key in _client_cache:
        return _client_cache[cache_key]
    if len(_client_cache) >= _MAX_CACHED_CLIENTS:
        oldest = next(iter(_client_cache))
        _client_cache.pop(oldest, None)
    client = factory(key)
    _client_cache[cache_key] = client
    return client


def gemini_client():
    from google import genai
    from google.genai import types as gt
    key = _env("GOOGLE_AI_API_KEY")
    if not key:
        raise RuntimeError("GOOGLE_AI_API_KEY is not set. Add it in API Keys or backend/.env.")
    return _cache_get_or_create(
        "google",
        key,
        lambda k: genai.Client(api_key=k, http_options=gt.HttpOptions(api_version="v1beta")),
    )


def openai_client():
    from openai import AsyncOpenAI
    key = _env("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set. Add it in API Keys or backend/.env.")
    return _cache_get_or_create(
        "openai",
        key,
        lambda k: AsyncOpenAI(api_key=k, timeout=45.0, max_retries=0),
    )


def xai_client():
    """xAI's API is OpenAI-compatible — reuse the OpenAI SDK with a different base URL."""
    from openai import AsyncOpenAI
    key = _env("XAI_API_KEY")
    if not key:
        raise RuntimeError("XAI_API_KEY is not set. Add it in API Keys or backend/.env.")
    return _cache_get_or_create(
        "xai",
        key,
        lambda k: AsyncOpenAI(
            api_key=k,
            base_url="https://api.x.ai/v1",
            timeout=45.0,
            max_retries=0,
        ),
    )


async def test_provider_key(provider: str, raw_key: str) -> Dict[str, Any]:
    """Validate an API key with a lightweight vendor endpoint without logging or echoing it."""
    key = (raw_key or "").strip()
    if not key:
        return {"ok": False, "message": "API key is empty."}
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            if provider == "google":
                r = await client.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    params={"key": key, "pageSize": 1},
                )
            elif provider == "openai":
                r = await client.get(
                    "https://api.openai.com/v1/models",
                    headers={"Authorization": f"Bearer {key}"},
                )
            elif provider == "xai":
                r = await client.get(
                    "https://api.x.ai/v1/models",
                    headers={"Authorization": f"Bearer {key}"},
                )
            elif provider == "anthropic":
                r = await client.get(
                    "https://api.anthropic.com/v1/models",
                    headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                )
            elif provider == "deepgram":
                r = await client.get(
                    "https://api.deepgram.com/v1/projects",
                    headers={"Authorization": f"Token {key}"},
                )
            else:
                return {"ok": False, "message": f"Unknown provider: {provider}"}

        if r.status_code < 300:
            return {"ok": True, "message": "Key verified successfully."}
        return {"ok": False, "message": f"Rejected by provider (HTTP {r.status_code})."}
    except Exception as exc:
        return {"ok": False, "message": f"Connection failed: {str(exc)[:120]}"}


# ---------- Retry helper ----------
_NON_RETRYABLE_TOKENS = (
    "400",
    "401",
    "403",
    "404",
    "invalid_argument",
    "permission_denied",
    "api_key_invalid",
    "invalid api key",
    "unauthorized",
    "billing",
    "insufficient_quota",
    "content_policy",
)


def _is_non_retryable(exc: Exception) -> bool:
    """Return True for permanent client/auth/billing errors that should not retry."""
    msg = str(exc).lower()
    return any(tok in msg for tok in _NON_RETRYABLE_TOKENS)


async def with_retries(fn, *, attempts: int = 3, base_delay: float = 2.0, what: str = "call"):
    last: Optional[BaseException] = None
    for i in range(attempts):
        try:
            return await fn()
        except Exception as exc:  # noqa: BLE001 — we re-raise the last one
            last = exc
            if _is_non_retryable(exc):
                logger.warning("%s failed with non-retryable error: %s", what, str(exc)[:200])
                raise
            if i < attempts - 1:
                delay = base_delay * (2 ** i)
                logger.warning("%s failed (attempt %d/%d): %s — retrying in %.1fs",
                               what, i + 1, attempts, str(exc)[:200], delay)
                await asyncio.sleep(delay)
    assert last is not None
    raise last


# ---------- Text LLMs (JSON out) ----------
def _extract_json(text: str) -> Any:
    text = (text or "").strip()
    # Strip ```json fences if a model adds them
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start:end + 1])
        raise


async def llm_json(provider: str, system: str, user: str, max_tokens: int = 8000) -> Any:
    """Ask an LLM for a JSON object. provider: claude | openai | gemini | grok."""
    m = models()
    if provider == "claude":
        key = _env("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        model = m["claude_text"]
        async with httpx.AsyncClient(timeout=180) as c:
            r = await c.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                         "content-type": "application/json"},
                json={"model": model, "max_tokens": max_tokens, "system": system,
                      "messages": [{"role": "user", "content": user}]},
            )
            if r.status_code == 404 or "not_found" in r.text.lower():
                logger.warning("Claude model '%s' not found; retrying with claude-3-5-sonnet-latest", model)
                r = await c.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                             "content-type": "application/json"},
                    json={"model": "claude-3-5-sonnet-latest", "max_tokens": max_tokens, "system": system,
                          "messages": [{"role": "user", "content": user}]},
                )
        if r.status_code >= 400:
            raise RuntimeError(f"Claude API {r.status_code}: {r.text[:300]}")
        data = r.json()
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        return _extract_json(text)

    if provider in ("openai", "grok"):
        client = openai_client() if provider == "openai" else xai_client()
        model = m["openai_text"] if provider == "openai" else m["grok_text"]
        try:
            resp = await client.chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                response_format={"type": "json_object"},
            )
        except Exception as exc:
            if "404" in str(exc) or "model_not_found" in str(exc).lower() or "does not exist" in str(exc).lower():
                fallback_model = "gpt-4o" if provider == "openai" else "grok-2-latest"
                logger.warning("%s model '%s' not found; retrying with %s", provider, model, fallback_model)
                resp = await client.chat.completions.create(
                    model=fallback_model,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                    response_format={"type": "json_object"},
                )
            else:
                raise
        return _extract_json(resp.choices[0].message.content or "")

    if provider == "gemini":
        from google.genai import types as gt
        model = m["gemini_text"]
        try:
            resp = await gemini_client().aio.models.generate_content(
                model=model,
                contents=[user],
                config=gt.GenerateContentConfig(
                    system_instruction=system,
                    response_mime_type="application/json",
                    temperature=0.7,
                ),
            )
        except Exception as exc:
            if "404" in str(exc) or "not found" in str(exc).lower():
                logger.warning("Gemini model '%s' not found; retrying with gemini-2.5-flash", model)
                resp = await gemini_client().aio.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=[user],
                    config=gt.GenerateContentConfig(
                        system_instruction=system,
                        response_mime_type="application/json",
                        temperature=0.7,
                    ),
                )
            else:
                raise
        return _extract_json(resp.text or "")

    raise ValueError(f"Unknown prompt provider: {provider}")


# ---------- Image generation ----------
def _save_png(image_bytes: bytes, out_path: str) -> str:
    from PIL import Image
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    try:
        img = Image.open(io.BytesIO(image_bytes))
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.save(out_path, "PNG", optimize=True)
    except Exception:
        with open(out_path, "wb") as f:
            f.write(image_bytes)
    return out_path


async def _download(url: str) -> bytes:
    async with httpx.AsyncClient(timeout=120, follow_redirects=True) as c:
        r = await c.get(url)
        r.raise_for_status()
        return r.content


async def generate_image(
    provider: str,
    prompt: str,
    out_path: str,
    aspect_ratio: str = "16:9",
    quality: str = "low",
) -> str:
    """Generate one image with the chosen provider and save it as PNG at out_path."""
    m = models()

    if provider == "grok":
        key = _env("XAI_API_KEY")
        if not key:
            raise RuntimeError("XAI_API_KEY is not set")
        body: Dict[str, Any] = {
            "model": m["grok_image"],
            "prompt": prompt,
            "n": 1,
            "response_format": "b64_json",
            "aspect_ratio": aspect_ratio,
        }
        if quality in ("low", "medium"):
            body["quality"] = quality
        async with httpx.AsyncClient(timeout=45) as c:
            r = await c.post(
                "https://api.x.ai/v1/images/generations",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=body,
            )
            # Older/other model versions may reject optional params — retry minimal body once.
            if r.status_code == 400 and ("quality" in body or "aspect_ratio" in body):
                logger.info("Grok rejected optional params (%s); retrying minimal body", r.text[:160])
                minimal = {k: v for k, v in body.items() if k not in ("quality",)}
                r = await c.post(
                    "https://api.x.ai/v1/images/generations",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json=minimal,
                )
        if r.status_code >= 400:
            raise RuntimeError(f"Grok image API {r.status_code}: {r.text[:300]}")
        item = (r.json().get("data") or [{}])[0]
        if item.get("b64_json"):
            return _save_png(base64.b64decode(item["b64_json"]), out_path)
        if item.get("url"):
            return _save_png(await _download(item["url"]), out_path)
        raise RuntimeError("Grok image API returned no image")

    if provider == "gemini":
        from google.genai import types as gt
        cfg_kwargs: Dict[str, Any] = {"response_modalities": ["TEXT", "IMAGE"]}
        try:
            cfg_kwargs["image_config"] = gt.ImageConfig(aspect_ratio=aspect_ratio)
        except Exception:  # older SDKs lack ImageConfig — fall back to prompt-only framing
            pass
        model = m["gemini_image"]
        try:
            resp = await asyncio.wait_for(
                gemini_client().aio.models.generate_content(
                    model=model,
                    contents=[prompt],
                    config=gt.GenerateContentConfig(**cfg_kwargs),
                ),
                timeout=45.0,
            )
        except Exception as exc:
            msg = str(exc).lower()
            if "404" in msg or "not found" in msg or "invalid_argument" in msg or "image_config" in msg:
                logger.warning("Gemini image model '%s' failed (%s); retrying with gemini-2.0-flash-exp-image-generation", model, str(exc)[:160])
                resp = await asyncio.wait_for(
                    gemini_client().aio.models.generate_content(
                        model="gemini-2.0-flash-exp-image-generation",
                        contents=[prompt],
                        config=gt.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"]),
                    ),
                    timeout=45.0,
                )
            else:
                raise
        for cand in resp.candidates or []:
            for part in (cand.content.parts if cand.content else []) or []:
                inline = getattr(part, "inline_data", None)
                if inline is not None and inline.data:
                    data = inline.data
                    if isinstance(data, str):
                        data = base64.b64decode(data)
                    return _save_png(data, out_path)
        raise RuntimeError("Gemini image model returned no image (possibly safety-filtered)")

    if provider == "openai":
        size = "1536x1024" if aspect_ratio == "16:9" else "1024x1536"
        q = quality if quality in ("low", "medium", "high", "auto") else "low"
        model = m["openai_image"]
        try:
            resp = await asyncio.wait_for(
                openai_client().images.generate(
                    model=model, prompt=prompt, size=size, quality=q, n=1,
                ),
                timeout=45.0,
            )
        except Exception as exc:
            msg = str(exc).lower()
            if ("404" in msg or "model_not_found" in msg) and model != "gpt-image-1-mini":
                logger.warning("OpenAI image model '%s' not found; retrying with gpt-image-1-mini", model)
                try:
                    resp = await asyncio.wait_for(
                        openai_client().images.generate(
                            model="gpt-image-1-mini", prompt=prompt, size=size, quality=q, n=1,
                        ),
                        timeout=45.0,
                    )
                except Exception as exc2:
                    msg2 = str(exc2).lower()
                    if "403" in msg2 or "404" in msg2 or "verified" in msg2 or "model_not_found" in msg2:
                        logger.warning("gpt-image-1-mini unavailable (%s); falling back to dall-e-3", str(exc2)[:160])
                        dalle_size = "1792x1024" if aspect_ratio == "16:9" else "1024x1792"
                        resp = await asyncio.wait_for(
                            openai_client().images.generate(
                                model="dall-e-3", prompt=prompt, size=dalle_size, response_format="b64_json", n=1,
                            ),
                            timeout=45.0,
                        )
                    else:
                        raise
            elif "403" in msg or "404" in msg or "verified" in msg or "model_not_found" in msg:
                logger.warning("OpenAI image model '%s' unavailable (%s); falling back to dall-e-3", model, str(exc)[:160])
                dalle_size = "1792x1024" if aspect_ratio == "16:9" else "1024x1792"
                resp = await asyncio.wait_for(
                    openai_client().images.generate(
                        model="dall-e-3", prompt=prompt, size=dalle_size, response_format="b64_json", n=1,
                    ),
                    timeout=45.0,
                )
            else:
                raise
        if not resp.data:
            raise RuntimeError("OpenAI image API returned no image")
        d = resp.data[0]
        if getattr(d, "b64_json", None):
            return _save_png(base64.b64decode(d.b64_json), out_path)
        if getattr(d, "url", None):
            return _save_png(await _download(d.url), out_path)
        raise RuntimeError("OpenAI image API returned no image")

    raise ValueError(f"Unknown image provider: {provider}")
