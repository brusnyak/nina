"""Multi-provider BYOK client & live model discovery (NVIDIA NIM, Gemini, OpenRouter, OpenAI-compatible)."""
from __future__ import annotations

import email.utils
import http.client
import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from .config import PROVIDER_DEFAULTS, NinaConfig, get_api_key_for_provider, mask_secrets
from .vault import NinaVault

DEFAULT_FALLBACK_ORDER: tuple[str, ...] = ("nim", "gemini", "openrouter", "litellm", "openai_compatible")
_COOLDOWN_LOCK = threading.Lock()
_PROVIDER_COOLDOWNS: dict[str, tuple[float, str]] = {}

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
    "decision-",
    "-image",
    "nano-banana",
    "transcribe",
    "lyria",
    "genie-",
    "omni-",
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

DEFAULT_EMBED_MODELS: dict[str, str] = {
    "gemini": "gemini-embedding-2",
    "nim": "nvidia/nv-embedqa-e5-v5",
    "openrouter": "openai/text-embedding-3-small",
    "litellm": "text-embedding-3-small",
    "openai_compatible": "nomic-embed-text",
}


def _safe_url(url: str) -> str:
    return url.split("?", 1)[0]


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
    safe_reason = mask_secrets(reason)[:160]
    with _COOLDOWN_LOCK:
        _PROVIDER_COOLDOWNS[provider] = (time.monotonic() + max(1.0, seconds), safe_reason)
    vault = _vault_cooldown_store()
    if vault is not None:
        try:
            vault.set_provider_cooldown(provider, safe_reason, seconds=seconds, model=model)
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
    req_headers = {"Accept": "application/json", "User-Agent": "nina-agent/0.4"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"

    safe_target = _safe_url(url)
    last_err: Exception | None = None
    for attempt in range(max_retries + 1):
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_text = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw_text)
            except json.JSONDecodeError as err:
                last_err = RuntimeError(f"Malformed JSON from {safe_target}: {err}")
                if attempt < max_retries:
                    time.sleep(1.0 * (2**attempt))
                    continue
                raise last_err from err
            if not isinstance(parsed, dict):
                raise RuntimeError(f"Unexpected JSON type from {safe_target}: {type(parsed).__name__}")
            return parsed
        except urllib.error.HTTPError as err:
            body = mask_secrets(err.read().decode("utf-8", errors="replace")[:400])
            last_err = RuntimeError(f"HTTP {err.code} from {safe_target}: {body}")
            if err.code in {429, 500, 502, 503, 504} and attempt < max_retries:
                retry_after_raw = err.headers.get("Retry-After") if err.headers else None
                delay = 1.0 * (2**attempt)
                if retry_after_raw:
                    try:
                        delay = min(15.0, max(0.5, float(retry_after_raw)))
                    except ValueError:
                        try:
                            dt = email.utils.parsedate_to_datetime(retry_after_raw)
                            if dt is not None:
                                delay = min(15.0, max(0.5, dt.timestamp() - time.time()))
                        except (TypeError, ValueError, OverflowError):
                            pass
                time.sleep(delay)
                continue
            raise last_err from err
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException, OSError) as err:
            last_err = RuntimeError(f"Network error contacting {safe_target}: {mask_secrets(str(err))}")
            if attempt < max_retries:
                time.sleep(1.0 * (2**attempt))
                continue
            raise last_err from err

    raise last_err or RuntimeError(f"Request failed for {safe_target}")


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


def _normalize_chat_response(provider: str, model: str, res: dict[str, Any]) -> dict[str, Any]:
    if res.get("error"):
        raise RuntimeError(f"Provider error ({provider}): {mask_secrets(str(res['error']))}")
    choices = res.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError(f"Provider ({provider}) returned no completion choices.")
    choice = choices[0] if isinstance(choices[0], dict) else {}
    msg = choice.get("message") or {}
    tool_calls = _parse_tool_calls(msg.get("tool_calls") or [])
    content = msg.get("content") or ""
    reasoning_content = msg.get("reasoning_content") or ""
    return {
        "provider": provider,
        "model": res.get("model", model),
        "content": content,
        "reasoning_content": reasoning_content,
        "tool_calls": tool_calls,
        "usage": res.get("usage") or {},
        "raw_message": {
            "role": "assistant",
            "content": msg.get("content") if msg.get("content") is not None else "",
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


def _http_sse_chat(
    provider: str,
    model: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: dict[str, Any],
    timeout: float = 90.0,
    max_retries: int = 2,
    on_token: Callable[[str], None] | None = None,
    on_reasoning_token: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    req_headers = {
        "Accept": "text/event-stream, application/json",
        "Content-Type": "application/json",
        "User-Agent": "nina-agent/0.4",
    }
    if headers:
        req_headers.update(headers)
    stream_payload = dict(payload)
    stream_payload["stream"] = True
    data = json.dumps(stream_payload).encode("utf-8")

    safe_target = _safe_url(url)
    last_err: Exception | None = None
    for attempt in range(max_retries + 1):
        if cancel_event is not None and cancel_event.is_set():
            raise KeyboardInterrupt("Cancelled by user")
        req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
        tokens_started = False
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp_headers = getattr(resp, "headers", None)
                ctype = str(resp_headers.get("Content-Type", "") if resp_headers else "").lower()
                if "application/json" in ctype and "text/event-stream" not in ctype:
                    raw_text = resp.read().decode("utf-8", errors="replace")
                    parsed = json.loads(raw_text)
                    if not isinstance(parsed, dict):
                        raise RuntimeError(f"Unexpected JSON type from {safe_target}: {type(parsed).__name__}")
                    normalized = _normalize_chat_response(provider, model, parsed)
                    if normalized.get("reasoning_content") and on_reasoning_token is not None:
                        on_reasoning_token(normalized["reasoning_content"])
                    if normalized.get("content") and on_token is not None:
                        on_token(normalized["content"])
                    return normalized

                resolved_model = model
                usage: dict[str, Any] = {}
                content_parts: list[str] = []
                reasoning_parts: list[str] = []
                tc_buckets: dict[int, dict[str, Any]] = {}
                saw_choice = False

                for raw_line in resp:
                    if cancel_event is not None and cancel_event.is_set():
                        raise KeyboardInterrupt("Cancelled by user")
                    line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                    stripped = line.strip()
                    if not stripped or stripped.startswith(":") or stripped.startswith("event:"):
                        continue
                    if not stripped.startswith("data:"):
                        if not saw_choice and stripped.startswith("{"):
                            try:
                                parsed = json.loads(stripped)
                                if isinstance(parsed, dict) and ("choices" in parsed or "error" in parsed):
                                    normalized = _normalize_chat_response(provider, model, parsed)
                                    if normalized.get("reasoning_content") and on_reasoning_token is not None:
                                        on_reasoning_token(normalized["reasoning_content"])
                                    if normalized.get("content") and on_token is not None:
                                        on_token(normalized["content"])
                                    return normalized
                            except json.JSONDecodeError:
                                pass
                        continue
                    data_str = stripped[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        if data_str == "[DONE]":
                            break
                        continue
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get("error"):
                        raise RuntimeError(f"Provider error ({provider}): {mask_secrets(str(chunk['error']))}")
                    if chunk.get("model"):
                        resolved_model = str(chunk["model"])
                    if isinstance(chunk.get("usage"), dict) and chunk["usage"]:
                        usage = chunk["usage"]

                    choices = chunk.get("choices")
                    if not isinstance(choices, list) or not choices:
                        continue
                    saw_choice = True
                    choice = choices[0] if isinstance(choices[0], dict) else {}
                    delta = choice.get("delta")
                    if not isinstance(delta, dict):
                        delta = choice.get("message") if isinstance(choice.get("message"), dict) else {}

                    r_piece = delta.get("reasoning_content")
                    if isinstance(r_piece, str) and r_piece:
                        tokens_started = True
                        reasoning_parts.append(r_piece)
                        if on_reasoning_token is not None:
                            on_reasoning_token(r_piece)

                    c_piece = delta.get("content")
                    if isinstance(c_piece, str) and c_piece:
                        tokens_started = True
                        content_parts.append(c_piece)
                        if on_token is not None:
                            on_token(c_piece)

                    raw_tcs = delta.get("tool_calls")
                    if isinstance(raw_tcs, list):
                        for pos, tc in enumerate(raw_tcs):
                            if not isinstance(tc, dict):
                                continue
                            tokens_started = True
                            idx = int(tc.get("index", pos) or 0)
                            bucket = tc_buckets.setdefault(
                                idx,
                                {"id": "", "function": {"name": "", "arguments": ""}},
                            )
                            if tc.get("id"):
                                bucket["id"] = str(tc["id"])
                            fn = tc.get("function")
                            if isinstance(fn, dict):
                                fn_name = fn.get("name")
                                if isinstance(fn_name, str) and fn_name:
                                    if bucket["function"]["name"] != fn_name:
                                        bucket["function"]["name"] += fn_name
                                fn_args = fn.get("arguments")
                                if isinstance(fn_args, str) and fn_args:
                                    bucket["function"]["arguments"] += fn_args
                                elif isinstance(fn_args, dict):
                                    bucket["function"]["arguments"] = json.dumps(fn_args)

                if cancel_event is not None and cancel_event.is_set():
                    raise KeyboardInterrupt("Cancelled by user")
                if not saw_choice and not content_parts and not tc_buckets:
                    raise RuntimeError(f"Provider ({provider}) returned no completion choices.")

                ordered_calls = [tc_buckets[i] for i in sorted(tc_buckets)]
                tool_calls = _parse_tool_calls(ordered_calls)
                content = "".join(content_parts)
                reasoning_content = "".join(reasoning_parts)
                return {
                    "provider": provider,
                    "model": resolved_model,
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
        except KeyboardInterrupt:
            raise
        except urllib.error.HTTPError as err:
            body = mask_secrets(err.read().decode("utf-8", errors="replace")[:400])
            last_err = RuntimeError(f"HTTP {err.code} from {safe_target}: {body}")
            if not tokens_started and err.code in {429, 500, 502, 503, 504} and attempt < max_retries:
                retry_after_raw = err.headers.get("Retry-After") if err.headers else None
                delay = 1.0 * (2**attempt)
                if retry_after_raw:
                    try:
                        delay = min(15.0, max(0.5, float(retry_after_raw)))
                    except ValueError:
                        try:
                            dt = email.utils.parsedate_to_datetime(retry_after_raw)
                            if dt is not None:
                                delay = min(15.0, max(0.5, dt.timestamp() - time.time()))
                        except (TypeError, ValueError, OverflowError):
                            pass
                time.sleep(delay)
                continue
            raise last_err from err
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException, OSError) as err:
            last_err = RuntimeError(f"Network error contacting {safe_target}: {mask_secrets(str(err))}")
            if not tokens_started and attempt < max_retries:
                time.sleep(1.0 * (2**attempt))
                continue
            raise last_err from err

    raise last_err or RuntimeError(f"Request failed for {safe_target}")


def discover_models(cfg: NinaConfig, chat_only: bool = True) -> list[str]:
    """Query the active provider's live /models endpoint and optionally filter to chat-capable models."""
    provider = cfg.provider
    meta = PROVIDER_DEFAULTS.get(provider, PROVIDER_DEFAULTS["openai_compatible"])
    api_key = get_api_key_for_provider(provider)

    if provider == "gemini":
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set. Run `nina setup` or add it to ~/.nina/.env.")
        data = _http_json(
            str(meta["models_url"]),
            headers={"x-goog-api-key": api_key},
            timeout=15.0,
        )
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


def _chat_completion_litellm(
    cfg: NinaConfig,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    model_override: str | None = None,
    thinking_level: str = "low",
    temperature: float = 0.25,
    max_tokens: int = 4096,
    timeout: float = 90.0,
    stream: bool = False,
    on_token: Callable[[str], None] | None = None,
    on_reasoning_token: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Optional LiteLLM backend when explicitly configured and `litellm` is installed."""
    import litellm  # type: ignore

    model = resolve_model(cfg, thinking_level=thinking_level, model_override=model_override)
    if "/" not in model and cfg.provider in {"gemini", "anthropic", "openrouter"}:
        model = f"{cfg.provider}/{model}"
    want_stream = bool(stream or on_token is not None or on_reasoning_token is not None)
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "timeout": timeout,
        "stream": want_stream,
    }
    api_key = get_api_key_for_provider(cfg.provider)
    if api_key:
        kwargs["api_key"] = api_key
    if cfg.base_url:
        kwargs["api_base"] = cfg.base_url
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = "auto"

    if cancel_event is not None and cancel_event.is_set():
        raise KeyboardInterrupt("Cancelled by user")

    if want_stream:
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tc_buckets: dict[int, dict[str, Any]] = {}
        resolved_model = model
        usage: dict[str, Any] = {}
        for chunk in litellm.completion(**kwargs):
            if cancel_event is not None and cancel_event.is_set():
                raise KeyboardInterrupt("Cancelled by user")
            if getattr(chunk, "model", None):
                resolved_model = str(chunk.model)
            if getattr(chunk, "usage", None):
                usage = dict(chunk.usage or {})
            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue
            delta = getattr(choices[0], "delta", None)
            if delta is None:
                continue
            r_piece = getattr(delta, "reasoning_content", None)
            if isinstance(r_piece, str) and r_piece:
                reasoning_parts.append(r_piece)
                if on_reasoning_token is not None:
                    on_reasoning_token(r_piece)
            c_piece = getattr(delta, "content", None)
            if isinstance(c_piece, str) and c_piece:
                content_parts.append(c_piece)
                if on_token is not None:
                    on_token(c_piece)
            raw_tcs = getattr(delta, "tool_calls", None) or []
            for pos, tc in enumerate(raw_tcs):
                idx = int(getattr(tc, "index", pos) or 0)
                bucket = tc_buckets.setdefault(idx, {"id": "", "function": {"name": "", "arguments": ""}})
                if getattr(tc, "id", None):
                    bucket["id"] = str(tc.id)
                fn = getattr(tc, "function", None)
                if fn is not None:
                    fn_name = getattr(fn, "name", None)
                    if isinstance(fn_name, str) and fn_name and bucket["function"]["name"] != fn_name:
                        bucket["function"]["name"] += fn_name
                    fn_args = getattr(fn, "arguments", None)
                    if isinstance(fn_args, str) and fn_args:
                        bucket["function"]["arguments"] += fn_args
        tool_calls = _parse_tool_calls([tc_buckets[i] for i in sorted(tc_buckets)])
        content = "".join(content_parts)
        reasoning_content = "".join(reasoning_parts)
        return {
            "provider": cfg.provider,
            "model": resolved_model,
            "content": content,
            "reasoning_content": reasoning_content,
            "tool_calls": tool_calls,
            "usage": usage,
            "raw_message": {
                "role": "assistant",
                "content": content,
                **(
                    {"tool_calls": [{"id": tc["id"], "type": "function", "function": tc["function"]} for tc in tool_calls]}
                    if tool_calls
                    else {}
                ),
            },
        }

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
                {"tool_calls": [{"id": tc["id"], "type": "function", "function": tc["function"]} for tc in tool_calls]}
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
    stream: bool = False,
    on_token: Callable[[str], None] | None = None,
    on_reasoning_token: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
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
                stream=stream,
                on_token=on_token,
                on_reasoning_token=on_reasoning_token,
                cancel_event=cancel_event,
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

    want_stream = bool(stream or on_token is not None or on_reasoning_token is not None)
    if want_stream:
        return _http_sse_chat(
            provider,
            model,
            f"{base}/chat/completions",
            headers=headers,
            payload=payload,
            timeout=timeout,
            on_token=on_token,
            on_reasoning_token=on_reasoning_token,
            cancel_event=cancel_event,
        )

    res = _http_json(
        f"{base}/chat/completions",
        method="POST",
        headers=headers,
        payload=payload,
        timeout=timeout,
    )
    return _normalize_chat_response(provider, model, res)


def _should_failover(err: Exception) -> bool:
    msg = str(err).lower()
    markers = (
        "402",
        "429",
        "529",
        "payment required",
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
    stream: bool = False,
    on_token: Callable[[str], None] | None = None,
    on_reasoning_token: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Unified chat + function-calling call with fallback chain & cooldown circuit breaker."""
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
        if cancel_event is not None and cancel_event.is_set():
            raise KeyboardInterrupt("Cancelled by user")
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
                stream=stream,
                on_token=on_token,
                on_reasoning_token=on_reasoning_token,
                cancel_event=cancel_event,
            )
            if errors:
                out["fallback_from"] = cfg.provider
                out["fallback_trace"] = errors
            return out
        except KeyboardInterrupt:
            raise
        except Exception as err:
            errors.append(f"{prov}: {mask_secrets(str(err))}")
            if not failover_enabled or idx == len(ordered) - 1 or not _should_failover(err):
                raise
            mark_provider_cooldown(prov, str(err), seconds=cooldown_seconds)

    raise RuntimeError(" ; ".join(errors) if errors else "No providers available.")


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
