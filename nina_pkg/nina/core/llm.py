"""OpenAI-compatible chat client (NIM, OpenRouter, Gemini OpenAI endpoint, LiteLLM, any base_url)."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

NIM_BASE = "https://integrate.api.nvidia.com/v1"
DEFAULT_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"


class LLMError(RuntimeError):
    pass


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]
    args_error: str | None = None


@dataclass
class Reply:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)  # the assistant message to append to history


def _parse_call(c: dict[str, Any]) -> ToolCall:
    fn = c.get("function") or {}
    raw = fn.get("arguments") or "{}"
    try:
        args = json.loads(raw) if isinstance(raw, str) else dict(raw)
        if not isinstance(args, dict):
            raise ValueError("arguments must be a JSON object")
        return ToolCall(str(c.get("id") or ""), str(fn.get("name") or ""), args)
    except (ValueError, TypeError) as err:
        return ToolCall(str(c.get("id") or ""), str(fn.get("name") or ""), {}, f"invalid arguments JSON: {err}")


class LLM:
    def __init__(self, base_url: str, model: str, api_key: str, timeout: int = 120, retries: int = 2,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.base_url, self.model, self._key = base_url.rstrip("/"), model, api_key
        self.timeout, self.retries, self._sleep = timeout, retries, sleep

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._key}"},
        )
        last = "no attempt"
        for attempt in range(self.retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                detail = (e.read() or b"").decode("utf-8", "replace")[:200].replace(self._key, "***")
                last = f"HTTP {e.code}: {detail}"
                if e.code not in (408, 429) and e.code < 500:
                    raise LLMError(last) from None
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last = f"network error: {str(e)[:120]}".replace(self._key, "***")
            if attempt < self.retries:
                self._sleep(2 ** attempt)
        raise LLMError(f"model call failed after {self.retries + 1} attempts: {last}")

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
             on_text: Callable[[str], None] | None = None) -> Reply:
        body: dict[str, Any] = {"model": self.model, "messages": messages}
        if tools:
            body["tools"] = tools
        data = self._post(body)
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"unexpected response shape: {str(data)[:200]}") from None
        text = msg.get("content") or ""
        if on_text and text:
            on_text(text)
        calls = [_parse_call(c) for c in (msg.get("tool_calls") or [])]
        raw: dict[str, Any] = {"role": "assistant", "content": text or None}
        if msg.get("tool_calls"):
            raw["tool_calls"] = msg["tool_calls"]
        return Reply(text=text, tool_calls=calls, usage=data.get("usage") or {}, raw=raw)


def llm_from_env(model: str | None = None, key_env: str = "NVIDIA_API_KEY", base_url: str | None = None) -> LLM:
    key = os.environ.get(key_env, "")
    if not key:
        raise LLMError(f"{key_env} is not set (run under `with-env`)")
    return LLM(base_url or os.environ.get("NINA_BASE_URL", NIM_BASE), model or os.environ.get("NINA_MODEL", DEFAULT_MODEL), key)
