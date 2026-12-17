"""Multi-provider BYOK client & live model discovery (NVIDIA NIM, Gemini, OpenRouter, OpenAI-compatible)."""
from __future__ import annotations

import http.client
import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any

from .config import PROVIDER_DEFAULTS, NinaConfig, get_api_key_for_provider
from .vault import NinaVault

DEFAULT_FALLBACK_ORDER: tuple[str, ...] = ("nim", "gemini", "openrouter", "litellm", "openai_compatible")
_COOLDOWN_LOCK = threading.Lock()
_PROVIDER_COOLDOWNS: dict[str, tuple[float, str]] = {}


def _vault_cooldown_store() -> NinaVault | None:
    try:
        return NinaVault()
    except Exception:
        return None


def clear_provider_cooldowns(provider: str | None = None) -> None:
    with _COOLDOWN_LOCK:
        if provider:
            _PROVIDER_COOLDOWNS.pop(provider, None)
        else:
            _PROVIDER_COOLDOWNS.clear()
    vault = _vault_cooldown_store()
    if vault is not None:
        try:
            vault.clear_provider_cooldown(provider)
        except Exception:
            pass


def mark_provider_cooldown(provider: str, reason: str, seconds: float = 60.0, model: str = "") -> None:
    with _COOLDOWN_LOCK:
        _PROVIDER_COOLDOWNS[provider] = (time.monotonic() + max(1.0, seconds), reason[:160])
    vault = _vault_cooldown_store()
    if vault is not None:
        try:
            vault.set_provider_cooldown(provider, reason, seconds=seconds, model=model)
        except Exception:
            pass


def get_provider_cooldowns() -> dict[str, dict[str, Any]]:
    now = time.monotonic()
    active: dict[str, dict[str, Any]] = {}
    vault = _vault_cooldown_store()
    if vault is not None:
        try:
            active.update(vault.get_active_cooldowns())
        except Exception:
            pass
    with _COOLDOWN_LOCK:
        expired = [p for p, (until, _) in _PROVIDER_COOLDOWNS.items() if until <= now]
        for p in expired:
            _PROVIDER_COOLDOWNS.pop(p, None)
        for p, (until, reason) in _PROVIDER_COOLDOWNS.items():
            active.setdefault(p, {"remaining_s": round(max(0.0, until - now), 1), "reason": reason})
    return active


def is_provider_in_cooldown(provider: str) -> bool:
    return provider in get_provider_cooldowns()


def configured_fallback_chain(cfg: NinaConfig) -> list[str]:
    custom = cfg.extra.get("fallback_order") if isinstance(cfg.extra, dict) else None
    raw_order = [str(p).strip() for p in custom] if isinstance(custom, list) and custom else list(DEFAULT_FALLBACK_ORDER)
    chain: list[str] = []
    if cfg.provider and cfg.provider not in chain:
        chain.append(cfg.provider)
    for cand in raw_order:
        if cand not in PROVIDER_DEFAULTS or cand in chain:
            continue
        if cand in {"openai_compatible", "litellm"}:
            has_local = bool(
                get_api_key_for_provider(cand)
                or (isinstance(cfg.extra, dict) and cfg.extra.get("allow_local_fallback"))
                or (cand == "litellm" and isinstance(cfg.extra, dict) and cfg.extra.get("litellm_proxy_url"))
            )
            if has_local:
                chain.append(cand)
        elif get_api_key_for_provider(cand):
            chain.append(cand)
    return chain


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
        raw_args = fn.get("arguments")
        parse_error = ""
        if raw_args is None or raw_args == "":
            args_dict: dict[str, Any] = {}
            raw_args_str = "{}"
        elif isinstance(raw_args, dict):
            args_dict = raw_args
            raw_args_str = json.dumps(raw_args)
        else:
            raw_args_str = str(raw_args)
            try:
                loaded = json.loads(raw_args_str)
                if isinstance(loaded, dict):
                    args_dict = loaded
                else:
                    args_dict = {}
                    parse_error = f"Expected JSON object for tool arguments, got {type(loaded).__name__}."
            except json.JSONDecodeError as err:
                args_dict = {}
                parse_error = f"Invalid JSON in tool arguments: {err}"
        entry: dict[str, Any] = {
            "id": str(tc.get("id") or f"call_{len(parsed)}"),
            "type": "function",
            "name": str(fn.get("name") or ""),
            "arguments": args_dict,
            "function": {
                "name": str(fn.get("name") or ""),
                "arguments": raw_args_str,
            },
        }
        if parse_error:
            entry["parse_error"] = parse_error
        parsed.append(entry)
    return parsed


def _chat_completion_litellm(
    cfg: NinaConfig,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    model_override: str | None = None,
    thinking_level: str = "low",
    temperature: float = 0.25,
    max_tokens: int = 4096,
    timeout: float = 90.0,
) -> dict[str, Any]:
    """Optional OSS LiteLLM SDK backend (supports 100+ providers when `litellm` is installed)."""
    import litellm  # type: ignore

    model = resolve_model(cfg, thinking_level=thinking_level, model_override=model_override)
    if "/" not in model and cfg.provider in {"gemini", "anthropic", "openrouter"}:
        model = f"{cfg.provider}/{model}"
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "timeout": timeout,
    }
    api_key = get_api_key_for_provider(cfg.provider)
    if api_key:
        kwargs["api_key"] = api_key
    if cfg.base_url:
        kwargs["api_base"] = cfg.base_url
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = "auto"

    resp = litellm.completion(**kwargs)
    choice = resp.choices[0]
    msg = choice.message
    content = getattr(msg, "content", None) or ""
    reasoning_content = getattr(msg, "reasoning_content", None) or ""
    raw_calls = getattr(msg, "tool_calls", None) or []
    dict_calls = []
    for tc in raw_calls:
        fn = getattr(tc, "function", None)
        dict_calls.append(
            {
                "id": getattr(tc, "id", None),
                "function": {
                    "name": getattr(fn, "name", "") if fn else "",
                    "arguments": getattr(fn, "arguments", "{}") if fn else "{}",
                },
            }
        )
    tool_calls = _parse_tool_calls(dict_calls)
    usage = dict(getattr(resp, "usage", None) or {})
    return {
        "provider": cfg.provider,
        "model": getattr(resp, "model", model) or model,
        "content": content,
        "reasoning_content": reasoning_content,
        "tool_calls": tool_calls,
        "usage": usage,
        "raw_message": {
            "role": "assistant",
            "content": content,
            **(
                {
                    "tool_calls": [
                        {"id": tc["id"], "type": "function", "function": tc["function"]}
                        for tc in tool_calls
                    ]
                }
                if tool_calls
                else {}
            ),
        },
    }


def _chat_completion_single(
    cfg: NinaConfig,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    model_override: str | None = None,
    thinking_level: str = "low",
    temperature: float = 0.25,
    max_tokens: int = 4096,
    timeout: float = 90.0,
) -> dict[str, Any]:
    provider = cfg.provider
    use_litellm = (
        isinstance(cfg.extra, dict) and str(cfg.extra.get("router", "")).lower() == "litellm"
    ) or provider == "anthropic"
    if use_litellm:
        try:
            return _chat_completion_litellm(
                cfg,
                messages,
                tools=tools,
                model_override=model_override,
                thinking_level=thinking_level,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=timeout,
            )
        except ImportError:
            if provider == "anthropic":
                raise RuntimeError(
                    "Anthropic direct routing requires `pip install litellm` or routing via OpenRouter/LiteLLM proxy."
                )

    meta = PROVIDER_DEFAULTS.get(provider, PROVIDER_DEFAULTS["openai_compatible"])
    api_key = get_api_key_for_provider(provider)
    if not api_key and provider not in {"openai_compatible", "litellm"}:
        raise RuntimeError(f"Missing {meta['env_key']}. Run `nina setup` or configure ~/.nina/.env.")

    proxy_override = (
        str(cfg.extra.get("litellm_proxy_url")).strip()
        if provider == "litellm" and isinstance(cfg.extra, dict) and cfg.extra.get("litellm_proxy_url")
        else ""
    )
    base = (proxy_override or cfg.base_url or str(meta["base_url"])).rstrip("/")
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
        "provider": provider,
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


def _should_failover(err: Exception) -> bool:
    msg = str(err).lower()
    markers = (
        "429",
        "529",
        "rate limit",
        "rate_limit",
        "usage limit",
        "quota",
        "insufficient_quota",
        "credit balance",
        "overloaded",
        "http 5",
        "network error",
        "timed out",
        "no completion choices",
        "malformed json",
        "missing ",
        "provider error",
    )
    return any(m in msg for m in markers)


def chat_completion(
    cfg: NinaConfig,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    model_override: str | None = None,
    thinking_level: str = "low",
    temperature: float = 0.25,
    max_tokens: int = 4096,
    timeout: float = 90.0,
    allow_failover: bool = True,
    cooldown_seconds: float = 60.0,
) -> dict[str, Any]:
    """Unified chat + function-calling call with LiteLLM-style fallback & cooldown circuit breaker."""
    failover_enabled = allow_failover and bool(
        cfg.extra.get("failover", True) if isinstance(cfg.extra, dict) else True
    )
    candidates = configured_fallback_chain(cfg) if failover_enabled else [cfg.provider]
    if not candidates:
        candidates = [cfg.provider]

    active_cooldowns = get_provider_cooldowns()
    ordered = [p for p in candidates if p not in active_cooldowns]
    if not ordered:
        ordered = candidates

    errors: list[str] = []
    for idx, prov in enumerate(ordered):
        is_primary = prov == cfg.provider
        cand_cfg = (
            cfg
            if is_primary
            else NinaConfig(
                provider=prov,
                model="",
                base_url=str(PROVIDER_DEFAULTS.get(prov, {}).get("base_url", "")),
                workdir=cfg.workdir,
                extra=cfg.extra,
            )
        )
        cand_model = model_override if is_primary else None
        try:
            out = _chat_completion_single(
                cand_cfg,
                messages,
                tools=tools,
                model_override=cand_model,
                thinking_level=thinking_level,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=timeout,
            )
            if errors:
                out["fallback_from"] = cfg.provider
                out["fallback_trace"] = errors
            return out
        except Exception as err:
            errors.append(f"{prov}: {err}")
            if not failover_enabled or idx == len(ordered) - 1 or not _should_failover(err):
                raise
            mark_provider_cooldown(prov, str(err), seconds=cooldown_seconds)

    raise RuntimeError(" ; ".join(errors) if errors else "No providers available.")


DEFAULT_EMBED_MODELS: dict[str, str] = {
    "gemini": "text-embedding-004",
    "nim": "nvidia/nv-embedqa-e5-v5",
    "openrouter": "openai/text-embedding-3-small",
    "litellm": "text-embedding-3-small",
    "openai_compatible": "nomic-embed-text",
}


def embed_text(
    cfg: NinaConfig,
    text: str,
    *,
    input_type: str = "query",
    timeout: float = 12.0,
) -> list[float] | None:
    """Compute a dense embedding vector via the active provider's /embeddings endpoint; returns None if unavailable."""
    clean = (text or "").strip()
    if not clean:
        return None
    prov = cfg.provider
    if prov == "anthropic":
        # Anthropic has no native embeddings endpoint; prefer Gemini/OpenRouter/NIM if keyed.
        for alt in ("gemini", "openrouter", "nim", "litellm"):
            if get_api_key_for_provider(alt):
                prov = alt
                break
        else:
            return None

    api_key = get_api_key_for_provider(prov)
    if not api_key and prov not in {"openai_compatible", "litellm"}:
        return None
    meta = PROVIDER_DEFAULTS.get(prov, PROVIDER_DEFAULTS["openai_compatible"])
    custom_model = cfg.extra.get("embedding_model") if isinstance(cfg.extra, dict) else ""
    emb_model = str(custom_model or DEFAULT_EMBED_MODELS.get(prov, "text-embedding-3-small")).strip()
    base = (cfg.base_url or str(meta["base_url"])).rstrip("/")
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload: dict[str, Any] = {"model": emb_model, "input": clean[:4000]}
    if prov == "nim":
        payload["input_type"] = input_type
    try:
        res = _http_json(
            f"{base}/embeddings",
            method="POST",
            headers=headers,
            payload=payload,
            timeout=timeout,
            max_retries=1,
        )
        data = res.get("data")
        if isinstance(data, list) and data and isinstance(data[0], dict):
            vec = data[0].get("embedding")
            if isinstance(vec, list) and vec:
                return [float(x) for x in vec]
    except Exception:
        return None
    return None

