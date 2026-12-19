"""OpenAI-compatible chat client with multi-key round-robin pool and 429 cooldowns."""
from __future__ import annotations

import email.utils, json, os, random, re, threading, time, urllib.error, urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable
from .keylog import append_record
from .models import DEFAULT_MODEL
from .sse import parse_openai_sse

NIM_BASE = "https://integrate.api.nvidia.com/v1"

class LLMError(RuntimeError): pass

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

def parse_retry_after(header: str | None, wall_clock: Callable[[], float] = time.time) -> float | None:
    if not header or not (raw := str(header).strip()): return None
    try: return max(0.0, float(raw))
    except ValueError: pass
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        return max(0.0, dt.timestamp() - wall_clock()) if dt is not None else None
    except (TypeError, ValueError, OverflowError): return None

class KeyPool:
    def __init__(self, keys: list[str], cooldown_s: float = 30.0, clock: Callable[[], float] = time.monotonic, start: int | None = None) -> None:
        uniq = list(dict.fromkeys(k for k in keys if k))
        if not uniq: raise LLMError("no API key provided")
        self.keys, self.cooldown_s, self._clock = uniq, cooldown_s, clock
        self._cursor = random.randrange(len(uniq)) if start is None else start % len(uniq)
        self._cooldown_until: dict[int, float] = {}; self._quarantined: dict[int, str] = {}; self._lock = threading.RLock()

    def __len__(self) -> int: return len(self.keys)
    def acquire(self) -> tuple[int, str] | None:
        with self._lock:
            now, n = self._clock(), len(self.keys)
            for step in range(n):
                idx = (self._cursor + step) % n
                if idx not in self._quarantined and self._cooldown_until.get(idx, 0.0) <= now:
                    self._cursor = (idx + 1) % n; return idx, self.keys[idx]
            return None

    def penalize(self, idx: int, seconds: float | None = None) -> None:
        with self._lock:
            now, wait = self._clock(), self.cooldown_s if seconds is None else min(max(seconds, 1.0), 120.0)
            self._cooldown_until[idx] = max(now, self._cooldown_until.get(idx, 0.0), now + wait)

    def quarantine(self, idx: int, reason: str = "auth error") -> None:
        with self._lock: self._quarantined[idx] = reason[:120]

    def has_healthy(self) -> bool:
        with self._lock: return len(self._quarantined) < len(self.keys)

    def wait_s(self) -> float:
        with self._lock:
            live = [self._cooldown_until.get(i, 0.0) for i in range(len(self.keys)) if i not in self._quarantined]
            return max(0.0, min(live) - self._clock()) if live else float("inf")

    def release_all(self) -> None:
        with self._lock: self._cooldown_until.clear()

class LLM:
    max_wait_s = 120.0

    def __init__(self, base_url: str, model: str, api_key: str | None = None, timeout: int = 120, retries: int = 2,
                 sleep: Callable[[float], None] = time.sleep, keys: list[str] | None = None,
                 cooldown_s: float = 30.0, clock: Callable[[], float] = time.monotonic, start: int | None = None,
                 cancel_event: threading.Event | None = None, key_names: list[str] | None = None,
                 key_log_path: Any = None) -> None:
        self.base_url, self.model, self.timeout, self.retries, self._sleep = base_url.rstrip("/"), model, timeout, retries, sleep
        self._cancel = cancel_event
        self._key_names, self._key_log_path = list(key_names or []), key_log_path
        self._pool = KeyPool(list(keys) if keys else ([api_key] if api_key else []), cooldown_s=cooldown_s, clock=clock, start=start)

    def _log_key(self, idx: int, tokens: int = 0) -> None:
        if self._key_log_path is None: return
        name = self._key_names[idx] if idx < len(self._key_names) else f"KEY_{idx}"
        append_record(self._key_log_path, ts=time.time(), key_name=name, key_index=idx,
                      key_count=len(self._pool), model=self.model, tokens=int(tokens or 0))

    def _sleep_cancelable(self, seconds: float) -> None:
        if self._cancel is not None:
            if self._cancel.wait(max(0.0, seconds)): raise KeyboardInterrupt("cancelled")
        else: self._sleep(max(0.0, seconds))

    def _acquire_waiting(self) -> tuple[int, str] | None:
        waited = 0.0
        while (nxt := self._pool.acquire()) is None:
            if not self._pool.has_healthy() or waited >= self.max_wait_s: return None
            wait = self._pool.wait_s()
            if wait == float("inf") or wait > self.max_wait_s - waited: return None
            chunk = min(max(wait, 0.05), 30.0, self.max_wait_s - waited)
            self._sleep_cancelable(chunk); waited += chunk
        return nxt

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        max_attempts, last, attempt = len(self._pool) + self.retries, "no attempt", 0
        if (nxt := self._acquire_waiting()) is None: raise LLMError("no API key available (all keys rate-limited or quarantined)")
        idx, key = nxt
        while True:
            if self._cancel is not None and self._cancel.is_set(): raise KeyboardInterrupt("cancelled")
            req = urllib.request.Request(f"{self.base_url}/chat/completions", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
            backoff = False
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r: data = json.loads(r.read())
                self._log_key(idx, (data.get("usage") or {}).get("total_tokens", 0))
                return data
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}: {(e.read() or b'').decode('utf-8', 'replace')[:200].replace(key, '***')}"
                if e.code == 429: self._pool.penalize(idx, parse_retry_after(e.headers.get("Retry-After") if e.headers else None))
                elif e.code in (401, 403):
                    self._pool.quarantine(idx, f"HTTP {e.code}")
                    if not self._pool.has_healthy(): raise LLMError(last) from None
                elif e.code == 408 or e.code >= 500: backoff = True
                else: raise LLMError(last) from None
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last, backoff = f"network error: {str(e)[:120]}".replace(key, "***"), True
            attempt += 1; self._log_key(idx, 0)
            if attempt >= max_attempts: raise LLMError(f"model call failed after {attempt} attempts: {last}")
            if (nxt := self._acquire_waiting()) is None:
                raise LLMError(f"model call failed after {attempt} attempts: {last} (all keys rate-limited or quarantined; waited up to {self.max_wait_s:.0f}s)")
            idx, key = nxt
            if backoff: self._sleep_cancelable((2 ** min(attempt - 1, 3)) * random.uniform(0.8, 1.2))

    def _post_stream(self, body: dict[str, Any], on_delta: Callable[[str], None]) -> dict[str, Any]:
        """Streaming post. Returns {'_sse': parsed} or {'_json': data} (provider ignored stream=true).
        Retries other keys only for failures before the first byte; mid-stream errors raise."""
        max_attempts, last, attempt = len(self._pool) + self.retries, "no attempt", 0
        if (nxt := self._acquire_waiting()) is None: raise LLMError("no API key available (all keys rate-limited or quarantined)")
        idx, key = nxt
        while True:
            if self._cancel is not None and self._cancel.is_set(): raise KeyboardInterrupt("cancelled")
            req = urllib.request.Request(f"{self.base_url}/chat/completions", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", "Accept": "text/event-stream",
                                                  "Authorization": f"Bearer {key}"})
            backoff = False
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    lines: list[str] = []
                    try:
                        for raw_line in r:
                            if self._cancel is not None and self._cancel.is_set(): raise KeyboardInterrupt("cancelled")
                            line = raw_line.decode("utf-8", "replace") if isinstance(raw_line, bytes) else str(raw_line)
                            lines.append(line)
                            for d in parse_openai_sse([line])["text_deltas"]: on_delta(d)
                    except (urllib.error.URLError, TimeoutError, OSError) as e:
                        self._log_key(idx, 0)
                        raise LLMError(f"stream interrupted: {str(e)[:120]}".replace(key, "***")) from None
                joined = "".join(lines).strip()
                if joined.startswith("{"):
                    data = json.loads(joined)
                    self._log_key(idx, (data.get("usage") or {}).get("total_tokens", 0))
                    return {"_json": data}
                parsed = parse_openai_sse(lines)
                self._log_key(idx, (parsed.get("usage") or {}).get("total_tokens", 0))
                return {"_sse": parsed}
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}: {(e.read() or b'').decode('utf-8', 'replace')[:200].replace(key, '***')}"
                if e.code == 429: self._pool.penalize(idx, parse_retry_after(e.headers.get("Retry-After") if e.headers else None))
                elif e.code in (401, 403):
                    self._pool.quarantine(idx, f"HTTP {e.code}")
                    if not self._pool.has_healthy(): raise LLMError(last) from None
                elif e.code == 408 or e.code >= 500: backoff = True
                else: raise LLMError(last) from None
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last, backoff = f"network error: {str(e)[:120]}".replace(key, "***"), True
            attempt += 1; self._log_key(idx, 0)
            if attempt >= max_attempts: raise LLMError(f"model call failed after {attempt} attempts: {last}")
            if (nxt := self._acquire_waiting()) is None:
                raise LLMError(f"model call failed after {attempt} attempts: {last} (all keys rate-limited or quarantined; waited up to {self.max_wait_s:.0f}s)")
            idx, key = nxt
            if backoff: self._sleep_cancelable((2 ** min(attempt - 1, 3)) * random.uniform(0.8, 1.2))

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
             on_text: Callable[[str], None] | None = None, tool_choice: Any = None) -> Reply:
        body: dict[str, Any] = {"model": self.model, "messages": messages, **({"tools": tools, **({"tool_choice": tool_choice} if tool_choice else {})} if tools else {})}
        if on_text is not None:
            body["stream"] = True
            out = self._post_stream(body, on_text)
            if "_sse" in out:
                p = out["_sse"]
                text = p["text"] or ""
                raw_calls = [{"id": tc.get("id") or "", "type": "function",
                              "function": {"name": tc.get("name") or "", "arguments": tc.get("arguments") or "{}"}} for tc in p["tool_calls"]]
                raw: dict[str, Any] = {"role": "assistant", "content": text or None, **({"tool_calls": raw_calls} if raw_calls else {})}
                return Reply(text, [_parse_call(c) for c in raw_calls], p["usage"] or {}, raw, p["reasoning"] or "")
            data = out["_json"]
        else:
            data = self._post(body)
        try: msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError): raise LLMError(f"unexpected response shape: {str(data)[:200]}") from None
        text = msg.get("content") or ""
        if on_text and text: on_text(text)
        raw: dict[str, Any] = {"role": "assistant", "content": text or None, **({"tool_calls": msg["tool_calls"]} if msg.get("tool_calls") else {})}
        return Reply(text, [_parse_call(c) for c in (msg.get("tool_calls") or [])], data.get("usage") or {},
                     raw, str(msg.get("reasoning_content") or msg.get("reasoning") or ""))

def env_key_slots(key_env: str = "NVIDIA_API_KEY", alt_envs: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """(env-name, value) pairs in pool order, de-duplicated by value (first name wins). Names only — safe to log."""
    names = [key_env, *alt_envs] + (["NVIDIA_API_KEY"] if key_env == "NVIDIA_API_KEY" else [])
    slots = [(n, os.environ[n].strip()) for n in names if n and os.environ.get(n, "").strip()]
    if key_env == "NVIDIA_API_KEY":
        slots.extend((k, os.environ[k].strip()) for k in sorted(
            (k for k in os.environ if re.fullmatch(r"NIM_\d+", k) and os.environ[k].strip()),
            key=lambda k: int(k.split("_", 1)[1])))
    seen, out = set(), []
    for name, val in slots:
        if val not in seen: seen.add(val); out.append((name, val))
    return out

def env_keys(key_env: str = "NVIDIA_API_KEY", alt_envs: tuple[str, ...] = ()) -> list[str]:
    return [v for _, v in env_key_slots(key_env, alt_envs)]

def llm_from_env(model: str | None = None, key_env: str = "NVIDIA_API_KEY", base_url: str | None = None,
                 alt_envs: tuple[str, ...] = (), cancel_event: threading.Event | None = None,
                 key_log_path: Any = None) -> LLM:
    if not (slots := env_key_slots(key_env, alt_envs)):
        hint = f"{key_env} is not set and no NIM_1..NIM_6 keys found" if key_env == "NVIDIA_API_KEY" else f"{key_env} is not set"
        raise LLMError(f"no API key: {hint}. Export them, or put KEY=VALUE lines in <home>/keys.env (chmod 0600)")
    return LLM(base_url or os.environ.get("NINA_BASE_URL", NIM_BASE), model or os.environ.get("NINA_MODEL", DEFAULT_MODEL),
               keys=[v for _, v in slots], key_names=[n for n, _ in slots], cancel_event=cancel_event, key_log_path=key_log_path)
