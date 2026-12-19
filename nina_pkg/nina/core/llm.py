"""OpenAI-compatible chat client (NIM, OpenRouter, Gemini OpenAI endpoint, LiteLLM, any base_url).

Keys come from the environment only. All keys (NIM_1..NIM_6 plus NVIDIA_API_KEY / key_env) form one
pool: calls round-robin across keys, a 429 puts that key on cooldown and immediately retries the next.
"""
from __future__ import annotations

import json
import random
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from .models import DEFAULT_MODEL

NIM_BASE = "https://integrate.api.nvidia.com/v1"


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
    reasoning: str = ""  # provider-reported thinking, shown to the user, never fed back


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


class KeyPool:
    """Round-robin key scheduler with per-key cooldown after a 429. Thread-safe enough for one process."""

    def __init__(self, keys: list[str], cooldown_s: float = 30.0, clock: Callable[[], float] = time.monotonic,
                 start: int | None = None) -> None:
        uniq = list(dict.fromkeys(k for k in keys if k))
        if not uniq:
            raise LLMError("no API key provided")
        self.keys = uniq
        self.cooldown_s = cooldown_s
        self._clock = clock
        self._cursor = random.randrange(len(uniq)) if start is None else start % len(uniq)  # processes started together must not all hit key 0 first
        self._cooldown_until: dict[int, float] = {}

    def __len__(self) -> int:
        return len(self.keys)

    def acquire(self) -> tuple[int, str] | None:
        now = self._clock()
        n = len(self.keys)
        for step in range(n):
            idx = (self._cursor + step) % n
            if self._cooldown_until.get(idx, 0.0) <= now:
                self._cursor = (idx + 1) % n
                return idx, self.keys[idx]
        return None

    def penalize(self, idx: int, seconds: float | None = None) -> None:
        """Cool a key down: the server's Retry-After when given (capped at 120 s), else the default."""
        now = self._clock()
        wait = self.cooldown_s if seconds is None else min(max(seconds, 1.0), 120.0)
        self._cooldown_until[idx] = max(now, self._cooldown_until.get(idx, 0.0)) + wait

    def wait_s(self) -> float:
        """Seconds until the first key is usable again (0 when one already is)."""
        now = self._clock()
        return max(0.0, min(self._cooldown_until.get(i, 0.0) for i in range(len(self.keys))) - now)

    def release_all(self) -> None:
        self._cooldown_until.clear()


class LLM:
    def __init__(self, base_url: str, model: str, api_key: str | None = None, timeout: int = 120, retries: int = 2,
                 sleep: Callable[[float], None] = time.sleep, keys: list[str] | None = None,
                 cooldown_s: float = 30.0, clock: Callable[[], float] = time.monotonic, start: int | None = None) -> None:
        self.base_url, self.model = base_url.rstrip("/"), model
        self.timeout, self.retries, self._sleep = timeout, retries, sleep
        pool_keys = list(keys) if keys else ([api_key] if api_key else [])
        self._pool = KeyPool(pool_keys, cooldown_s=cooldown_s, clock=clock, start=start)

    max_wait_s = 120.0

    def _acquire_waiting(self) -> tuple[int, str] | None:
        """A key whose cooldown has ended. Waits for the earliest one; never reuses a cooling key early."""
        waited = 0.0
        while True:
            nxt = self._pool.acquire()
            if nxt is not None:
                return nxt
            if waited >= self.max_wait_s:
                return None
            chunk = min(max(self._pool.wait_s(), 1.0), 30.0, self.max_wait_s - waited)
            self._sleep(chunk)
            waited += chunk

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        max_attempts = len(self._pool) + self.retries
        last = "no attempt"
        attempt = 0
        nxt = self._acquire_waiting()
        if nxt is None:
            raise LLMError("no API key became available before the wait limit")
        idx, key = nxt
        while True:
            req = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            )
            backoff = False
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                detail = (e.read() or b"").decode("utf-8", "replace")[:200].replace(key, "***")
                last = f"HTTP {e.code}: {detail}"
                if e.code == 429:
                    ra = e.headers.get("Retry-After") if e.headers else None
                    try:
                        self._pool.penalize(idx, float(ra) if ra else None)
                    except ValueError:
                        self._pool.penalize(idx)
                elif e.code == 408 or e.code >= 500:
                    backoff = True
                else:
                    raise LLMError(last) from None
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last = f"network error: {str(e)[:120]}".replace(key, "***")
                backoff = True
            attempt += 1
            if attempt >= max_attempts:
                raise LLMError(f"model call failed after {attempt} attempts: {last}")
            nxt = self._acquire_waiting()
            if nxt is None:
                raise LLMError(f"model call failed after {attempt} attempts: {last} (all keys rate-limited; waited {self.max_wait_s:.0f}s)")
            idx, key = nxt
            if backoff:
                self._sleep(2 ** min(attempt - 1, 3))

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
             on_text: Callable[[str], None] | None = None, tool_choice: Any = None) -> Reply:
        body: dict[str, Any] = {"model": self.model, "messages": messages}
        if tools:
            body["tools"] = tools
            if tool_choice:
                body["tool_choice"] = tool_choice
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
        reasoning = str(msg.get("reasoning_content") or msg.get("reasoning") or "")
        return Reply(text=text, tool_calls=calls, usage=data.get("usage") or {}, raw=raw, reasoning=reasoning)


def env_keys(key_env: str = "NVIDIA_API_KEY", alt_envs: tuple[str, ...] = ()) -> list[str]:
    """Ordered, de-duplicated provider keys; NIM also pools NIM_1..NIM_6 (and other NIM_n)."""
    names = [key_env, *alt_envs]
    if key_env == "NVIDIA_API_KEY":
        names.append("NVIDIA_API_KEY")
    keys = [os.environ.get(n, "").strip() for n in names if n]
    keys = [k for k in keys if k]
    if key_env == "NVIDIA_API_KEY":
        nim = sorted((k for k in os.environ if re.fullmatch(r"NIM_\d+", k) and os.environ[k].strip()),
                     key=lambda k: int(k.split("_", 1)[1]))
        keys.extend(os.environ[k].strip() for k in nim)
    return list(dict.fromkeys(keys))


def llm_from_env(model: str | None = None, key_env: str = "NVIDIA_API_KEY", base_url: str | None = None,
                 alt_envs: tuple[str, ...] = ()) -> LLM:
    keys = env_keys(key_env, alt_envs)
    if not keys:
        if key_env == "NVIDIA_API_KEY":
            raise LLMError(f"no API key: {key_env} is not set and no NIM_1..NIM_6 keys found. Export them, or put KEY=VALUE lines in <home>/keys.env (chmod 600)")
        raise LLMError(f"no API key: {key_env} is not set (export it, or put it in <home>/keys.env with chmod 600)")
    resolved = model or os.environ.get("NINA_MODEL", DEFAULT_MODEL)
    return LLM(base_url or os.environ.get("NINA_BASE_URL", NIM_BASE), resolved, keys=keys)
