"""Multi-provider BYOK client & live model discovery (NVIDIA NIM, Gemini, OpenRouter, OpenAI-compatible)."""
from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
from typing import Any

from .config import PROVIDER_DEFAULTS, NinaConfig, get_api_key_for_provider

NON_CHAT_PATTERNS = (
    "embed",
    "rerank",
    "safety-guard",
    "guard",
    "video-detector",
    "gliner",
    "-pii",
    "starcoder2",
    "nvclip",
    "bge-",
    "whisper",
    "tts",
    "ocr",
    "parse",
    "deplot",
    "paligemma",
    "kosmos",
    "shield",
    "reward",
    "calibration",
    "decision-8b",
)

NIM_PREFERRED_ORDER = (
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
    "nvidia/nemotron-3.5-bolt-e4b",
    "moonshotai/kimi-k3.1-pro",
    "minimaxai/minimax-m3.1-flash",
    "google/gemma-3-12b-it",
)


def is_chat_model(model_id: str) -> bool:
    lower = model_id.strip().lower()
    if not lower:
        return False
    return not any(pat in lower for pat in NON_CHAT_PATTERNS)


def _http_json(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 30.0,
    max_retries: int = 2,
) -> dict[str, Any]:
    req_headers = {"Accept": "application/json", "User-Agent": "nina-agent/0.3"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"

    last_err: Exception | None = None
    for attempt in range(max_retries + 1):
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_text = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw_text)
            except json.JSONDecodeError as err:
                last_err = RuntimeError(f"Malformed JSON from {url}: {err}")
                if attempt < max_retries:
                    time.sleep(1.0 * (2**attempt))
                    continue
                raise last_err from err
            if not isinstance(parsed, dict):
                raise RuntimeError(f"Unexpected JSON type from {url}: {type(parsed).__name__}")
            return parsed
        except urllib.error.HTTPError as err:
            body = err.read().decode("utf-8", errors="replace")[:400]
            last_err = RuntimeError(f"HTTP {err.code} from {url}: {body}")
            if err.code in {429, 500, 502, 503, 504} and attempt < max_retries:
                retry_after_raw = err.headers.get("Retry-After") if err.headers else None
                delay = 1.0 * (2**attempt)
                if retry_after_raw:
                    try:
                        delay = min(15.0, max(0.5, float(retry_after_raw)))
                    except ValueError:
                        pass
                time.sleep(delay)
                continue
            raise last_err from err
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException, OSError) as err:
            last_err = RuntimeError(f"Network error contacting {url}: {err}")
            if attempt < max_retries:
                time.sleep(1.0 * (2**attempt))
                continue
            raise last_err from err

    raise last_err or RuntimeError(f"Request failed for {url}")


def discover_models(cfg: NinaConfig, chat_only: bool = True) -> list[str]:
    """Query the active provider's live /models endpoint and optionally filter to chat-capable models."""
    provider = cfg.provider
    meta = PROVIDER_DEFAULTS.get(provider, PROVIDER_DEFAULTS["openai_compatible"])
    api_key = get_api_key_for_provider(provider)

    if provider == "gemini":
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set. Run `nina setup` or add it to ~/.nina/.env.")
        url = f"{meta['models_url']}?key={api_key}"
        data = _http_json(url, timeout=15.0)
        models: list[str] = []
        for item in data.get("models", []):
            name = str(item.get("name", "")).replace("models/", "")
            methods = item.get("supportedGenerationMethods", [])
            if name and ("generateContent" in methods or not methods):
                if not chat_only or is_chat_model(name):
                    models.append(name)
        return models

    base = (cfg.base_url or str(meta["base_url"])).rstrip("/")
    url = f"{base}/models"
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    data = _http_json(url, headers=headers, timeout=15.0)
    raw_models = [str(m.get("id")) for m in data.get("data", []) if m.get("id")]
    if not chat_only:
        return raw_models
    filtered = [m for m in raw_models if is_chat_model(m)]
    if not filtered:
        return raw_models
    if provider == "nim":
        priority = {name: idx for idx, name in enumerate(NIM_PREFERRED_ORDER)}
        filtered.sort(key=lambda m: (priority.get(m, 999), m))
    return filtered


def resolve_model(cfg: NinaConfig, thinking_level: str = "low", model_override: str | None = None) -> str:
    """Resolve an explicit model, tier default, or live-discovered chat model."""
    if model_override and model_override.strip() and model_override.strip().lower() != "auto":
        return model_override.strip()
    if cfg.model and cfg.model.strip() and cfg.model.strip().lower() != "auto":
        return cfg.model.strip()

    meta = PROVIDER_DEFAULTS.get(cfg.provider, PROVIDER_DEFAULTS["openai_compatible"])
    tier_models = meta.get("tier_models") or {}
    preferred = tier_models.get(thinking_level) or tier_models.get("low")

    try:
        discovered = discover_models(cfg, chat_only=True)
    except Exception:
        discovered = []

    if preferred and (not discovered or preferred in discovered):
        return str(preferred)
    if discovered:
        return discovered[0]
    if preferred:
        return str(preferred)
    raise RuntimeError(f"No chat models discovered for provider `{cfg.provider}`.")


def _parse_tool_calls(raw_calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for tc in raw_calls:
        fn = tc.get("function") or {}
        raw_args = fn.get("arguments") or "{}"
        if isinstance(raw_args, dict):
            args_dict = raw_args
            raw_args_str = json.dumps(raw_args)
        else:
            raw_args_str = str(raw_args)
            try:
                loaded = json.loads(raw_args_str)
                args_dict = loaded if isinstance(loaded, dict) else {}
            except json.JSONDecodeError:
                args_dict = {}
        parsed.append(
            {
                "id": str(tc.get("id") or f"call_{len(parsed)}"),
                "type": "function",
                "name": str(fn.get("name") or ""),
                "arguments": args_dict,
                "function": {
                    "name": str(fn.get("name") or ""),
                    "arguments": raw_args_str,
                },
            }
        )
    return parsed


def chat_completion(
    cfg: NinaConfig,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    model_override: str | None = None,
    thinking_level: str = "low",
    temperature: float = 0.25,
    max_tokens: int = 2048,
    timeout: float = 90.0,
) -> dict[str, Any]:
    """Unified chat + function-calling call across NIM, Gemini, OpenRouter, and OpenAI-compatible endpoints."""
    provider = cfg.provider
    meta = PROVIDER_DEFAULTS.get(provider, PROVIDER_DEFAULTS["openai_compatible"])
    api_key = get_api_key_for_provider(provider)
    if not api_key and provider != "openai_compatible":
        raise RuntimeError(f"Missing {meta['env_key']}. Run `nina setup` or configure ~/.nina/.env.")

    base = (cfg.base_url or str(meta["base_url"])).rstrip("/")
    model = resolve_model(cfg, thinking_level=thinking_level, model_override=model_override)

    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if provider == "openrouter":
        headers["HTTP-Referer"] = "https://github.com/nina-agent"
        headers["X-Title"] = "Nina Agent"

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    res = _http_json(
        f"{base}/chat/completions",
        method="POST",
        headers=headers,
        payload=payload,
        timeout=timeout,
    )
    if res.get("error"):
        raise RuntimeError(f"Provider error ({provider}): {res['error']}")
    choices = res.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError(f"Provider ({provider}) returned no completion choices.")
    choice = choices[0] if isinstance(choices[0], dict) else {}
    msg = choice.get("message") or {}
    tool_calls = _parse_tool_calls(msg.get("tool_calls") or [])

    return {
        "model": res.get("model", model),
        "content": msg.get("content") or "",
        "reasoning_content": msg.get("reasoning_content") or "",
        "tool_calls": tool_calls,
        "usage": res.get("usage") or {},
        "raw_message": {
            "role": "assistant",
            "content": msg.get("content"),
            **(
                {
                    "tool_calls": [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": tc["function"],
                        }
                        for tc in tool_calls
                    ]
                }
                if tool_calls
                else {}
            ),
        },
    }
