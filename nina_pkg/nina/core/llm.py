"""OpenAI-compatible chat client with multi-key round-robin pool and 429 cooldowns."""
from __future__ import annotations

import json, os, random, re, time, urllib.error, urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from .models import DEFAULT_MODEL

NIM_BASE = "https://integrate.api.nvidia.com/v1"


class LLMError(RuntimeError):
    pass


@dataclass
class ToolCall:
    id: str; name: str; args: dict[str, Any]; args_error: str | None = None


@dataclass
class Reply:
    text: str; tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict); raw: dict[str, Any] = field(default_factory=dict); reasoning: str = ""


def _parse_call(c: dict[str, Any]) -> ToolCall:
    fn = c.get("function") or {}
    try:
        args = json.loads(raw) if isinstance((raw := fn.get("arguments") or "{}"), str) else dict(raw)
        if not isinstance(args, dict): raise ValueError("arguments must be a JSON object")
        return ToolCall(str(c.get("id") or ""), str(fn.get("name") or ""), args)
    except (ValueError, TypeError) as err:
        return ToolCall(str(c.get("id") or ""), str(fn.get("name") or ""), {}, f"invalid arguments JSON: {err}")


class KeyPool:
    def __init__(self, keys: list[str], cooldown_s: float = 30.0, clock: Callable[[], float] = time.monotonic, start: int | None = None) -> None:
        uniq = list(dict.fromkeys(k for k in keys if k))
        if not uniq:
            raise LLMError("no API key provided")
        self.keys, self.cooldown_s, self._clock = uniq, cooldown_s, clock
        self._cursor = random.randrange(len(uniq)) if start is None else start % len(uniq)
        self._cooldown_until: dict[int, float] = {}

    def __len__(self) -> int:
        return len(self.keys)

    def acquire(self) -> tuple[int, str] | None:
        now, n = self._clock(), len(self.keys)
        for step in range(n):
            idx = (self._cursor + step) % n
            if self._cooldown_until.get(idx, 0.0) <= now:
                self._cursor = (idx + 1) % n
                return idx, self.keys[idx]
        return None

    def penalize(self, idx: int, seconds: float | None = None) -> None:
        now = self._clock()
        wait = self.cooldown_s if seconds is None else min(max(seconds, 1.0), 120.0)
        self._cooldown_until[idx] = max(now, self._cooldown_until.get(idx, 0.0)) + wait

    def wait_s(self) -> float:
        return max(0.0, min(self._cooldown_until.get(i, 0.0) for i in range(len(self.keys))) - self._clock())

    def release_all(self) -> None:
        self._cooldown_until.clear()


class LLM:
    max_wait_s = 120.0

    def __init__(self, base_url: str, model: str, api_key: str | None = None, timeout: int = 120, retries: int = 2,
                 sleep: Callable[[float], None] = time.sleep, keys: list[str] | None = None,
                 cooldown_s: float = 30.0, clock: Callable[[], float] = time.monotonic, start: int | None = None) -> None:
        self.base_url, self.model, self.timeout, self.retries, self._sleep = base_url.rstrip("/"), model, timeout, retries, sleep
        self._pool = KeyPool(list(keys) if keys else ([api_key] if api_key else []), cooldown_s=cooldown_s, clock=clock, start=start)

    def _acquire_waiting(self) -> tuple[int, str] | None:
        waited = 0.0
        while (nxt := self._pool.acquire()) is None:
            if waited >= self.max_wait_s:
                return None
            chunk = min(max(self._pool.wait_s(), 1.0), 30.0, self.max_wait_s - waited)
            self._sleep(chunk); waited += chunk
        return nxt

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        max_attempts, last, attempt = len(self._pool) + self.retries, "no attempt", 0
        if (nxt := self._acquire_waiting()) is None:
            raise LLMError("no API key became available before the wait limit")
        idx, key = nxt
        while True:
            req = urllib.request.Request(f"{self.base_url}/chat/completions", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
            backoff = False
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}: {(e.read() or b'').decode('utf-8', 'replace')[:200].replace(key, '***')}"
                if e.code == 429:
                    ra = e.headers.get("Retry-After") if e.headers else None
                    try: self._pool.penalize(idx, float(ra) if ra else None)
                    except ValueError: self._pool.penalize(idx)
                elif e.code == 408 or e.code >= 500:
                    backoff = True
                else:
                    raise LLMError(last) from None
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last, backoff = f"network error: {str(e)[:120]}".replace(key, "***"), True
            attempt += 1
            if attempt >= max_attempts:
                raise LLMError(f"model call failed after {attempt} attempts: {last}")
            if (nxt := self._acquire_waiting()) is None:
                raise LLMError(f"model call failed after {attempt} attempts: {last} (all keys rate-limited; waited {self.max_wait_s:.0f}s)")
            idx, key = nxt
            if backoff:
                self._sleep(2 ** min(attempt - 1, 3))

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
             on_text: Callable[[str], None] | None = None, tool_choice: Any = None) -> Reply:
        body: dict[str, Any] = {"model": self.model, "messages": messages, **({"tools": tools, **({"tool_choice": tool_choice} if tool_choice else {})} if tools else {})}
        data = self._post(body)
        try: msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError): raise LLMError(f"unexpected response shape: {str(data)[:200]}") from None
        text = msg.get("content") or ""
        if on_text and text: on_text(text)
        raw: dict[str, Any] = {"role": "assistant", "content": text or None, **({"tool_calls": msg["tool_calls"]} if msg.get("tool_calls") else {})}
        return Reply(text, [_parse_call(c) for c in (msg.get("tool_calls") or [])], data.get("usage") or {},
                     raw, str(msg.get("reasoning_content") or msg.get("reasoning") or ""))


def env_keys(key_env: str = "NVIDIA_API_KEY", alt_envs: tuple[str, ...] = ()) -> list[str]:
    names = [key_env, *alt_envs] + (["NVIDIA_API_KEY"] if key_env == "NVIDIA_API_KEY" else [])
    keys = [os.environ.get(n, "").strip() for n in names if n and os.environ.get(n, "").strip()]
    if key_env == "NVIDIA_API_KEY":
        keys.extend(os.environ[k].strip() for k in sorted((k for k in os.environ if re.fullmatch(r"NIM_\d+", k) and os.environ[k].strip()), key=lambda k: int(k.split("_", 1)[1])))
    return list(dict.fromkeys(keys))


def llm_from_env(model: str | None = None, key_env: str = "NVIDIA_API_KEY", base_url: str | None = None, alt_envs: tuple[str, ...] = ()) -> LLM:
    if not (keys := env_keys(key_env, alt_envs)):
        hint = f"{key_env} is not set and no NIM_1..NIM_6 keys found" if key_env == "NVIDIA_API_KEY" else f"{key_env} is not set"
        raise LLMError(f"no API key: {hint}. Export them, or put KEY=VALUE lines in <home>/keys.env (chmod 600)")
    return LLM(base_url or os.environ.get("NINA_BASE_URL", NIM_BASE), model or os.environ.get("NINA_MODEL", DEFAULT_MODEL), keys=keys)
