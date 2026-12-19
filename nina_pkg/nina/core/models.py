"""Model catalog and per-task routing persisted at <home>/models.json."""
from __future__ import annotations

import json, re
from pathlib import Path
from typing import Any

DEFAULT_MODEL, CATALOG_VERSION, MIN_RUNS = "nvidia/nemotron-3.5-super-vl-120b-a12b", 1, 1
TASK_CLASSES = ("chat", "explain", "edit", "fix", "plan")
_TOOL_KNOWN = {"nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-3.5-super-vl-120b-a12b", "gemini-helium", "gemini-4-hydrogen", "gemini-4-neon"}
_SEED_IDS = (
    "nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", "nvidia/nemotron-3.5-bolt-e4b", "moonshotai/kimi-k3.1-pro",
    "minimaxai/minimax-m3.1-flash", "qwen/qwen4-35b-a3b", "z-ai/glm-5.3-flash", "stepfun-ai/step-5-preview",
    "thinkingmachines/inkling-2-mini", "thinkingmachines/inkling-2-small", "poolside/laguna-xs-2.1",
    "gemini-helium", "gemini-4-hydrogen", "gemini-4-neon", "gemini-3.5-flash-lite", "google/gemma-3-12b-it", "google/gemma-3-4b-it",
)
# Context windows from the models.dev snapshot bundled with OpenCode (ea61326):
# 120b-super-vl ctx=1048576/output=8192, lightning-30b ctx=1000000/output=262144.
# NIM /v1/models carries no context field; unknown models fall back to 200k.
_CTX = {"nvidia/nemotron-3.5-super-vl-120b-a12b": (1048576, 8192), "nvidia/nemotron-3.5-lightning-30b-a3b": (1000000, 262144)}
UNKNOWN_CTX = 200_000

def ctx_for(model: str, home: Path | None = None) -> int:
    info = (load_catalog(home).get("models") or {}).get(model) or {}
    ctx = info.get("ctx")
    return int(ctx) if isinstance(ctx, int) and ctx > 0 else UNKNOWN_CTX

_RULES = (
    (re.compile(r"\b(fix|repair|debug|bug|broken|failing|fails|failure|error|traceback|pytest|regression)\b", re.I), "fix"),
    (re.compile(r"\b(plan|roadmap|design|architecture|spec|strategy|approach)\b", re.I), "plan"),
    (re.compile(r"\b(add|create|write|edit|change|modify|update|rename|move|refactor|implement|remove|delete|patch)\b", re.I), "edit"),
)
_EXPLAIN = re.compile(r"\b(what|why|how|where|which|who|explain|describe|summari[sz]e|tell me about|show me|find|count|list)\b", re.I)

def classify_task(prompt: str) -> str:
    if not (p := (prompt or "").strip()): return "chat"
    for rx, cls in _RULES:
        if rx.search(p): return cls
    return "explain" if (_EXPLAIN.search(p) or p.endswith("?")) else "chat"

def catalog_path(home: Path | None = None) -> Path:
    return (Path(home) if home is not None else Path.home() / ".nina") / "models.json"

def _empty_catalog() -> dict[str, Any]:
    return {"version": CATALOG_VERSION, "default": DEFAULT_MODEL,
            "models": {mid: {"id": mid, "tools": True if mid in _TOOL_KNOWN else None, "ctx": _CTX.get(mid, (None, None))[0], "max_out": _CTX.get(mid, (None, None))[1], "stats": {}} for mid in _SEED_IDS}}

def load_catalog(home: Path | None = None) -> dict[str, Any]:
    base, p = _empty_catalog(), catalog_path(home)
    try: data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
    except (OSError, json.JSONDecodeError): return base
    if not isinstance(data, dict): return base
    for mid, info in (data.get("models") or {}).items():
        if isinstance(mid, str) and isinstance(info, dict):
            merged = {**base["models"].get(mid, {"id": mid, "tools": None, "stats": {}}), **info, "id": mid}
            merged["stats"] = merged["stats"] if isinstance(merged.get("stats"), dict) else {}
            base["models"][mid] = merged
    if isinstance(data.get("default"), str) and data["default"]: base["default"] = data["default"]
    return base

def save_catalog(catalog: dict[str, Any], home: Path | None = None) -> Path:
    p = catalog_path(home); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp"); tmp.write_text(json.dumps(catalog, indent=2, sort_keys=True), encoding="utf-8"); tmp.replace(p)
    return p

def _avg(st: dict[str, Any], total: str, count: str) -> float:
    return (float(st.get(total) or 0.0) / n) if (n := int(st.get(count) or 0)) > 0 else float("inf")

def _combined(stats: dict[str, Any]) -> dict[str, Any]:
    out = {"runs": 0, "ok": 0, "tok_sum": 0, "tok_n": 0, "sec_sum": 0.0, "sec_n": 0}
    for st in stats.values():
        if isinstance(st, dict):
            for k in ("runs", "ok", "tok_sum", "tok_n", "sec_n"): out[k] += int(st.get(k) or 0)
            out["sec_sum"] += float(st.get("sec_sum") or 0.0)
    return out

def _rank(models: dict[str, Any], pick) -> str | None:
    scored = [(int(st.get("ok") or 0) / int(st["runs"]), -_avg(st, "tok_sum", "tok_n"), -_avg(st, "sec_sum", "sec_n"), mid)
              for mid, info in models.items()
              if info.get("tools") is not False and isinstance((st := pick(info.get("stats") or {})), dict) and int(st.get("runs") or 0) >= MIN_RUNS]
    return max(scored)[3] if scored else None

def best_for(catalog: dict[str, Any], task_class: str) -> str | None:
    models = catalog.get("models") or {}
    return _rank(models, lambda s: s.get(task_class)) or _rank(models, _combined)

def choose_model(*, prompt: str = "", home: Path | None = None, requested: str | None = None, task_class: str | None = None) -> str:
    if (req := (requested or "").strip()) and req.lower() != "auto": return req
    cat = load_catalog(home)
    return best_for(cat, task_class or classify_task(prompt)) or cat.get("default") or DEFAULT_MODEL

def record(home: Path | None, model: str, task_class: str, ok: bool, tokens: int = 0, secs: float = 0.0, judged: bool = True) -> dict[str, Any]:
    cls, cat = (task_class if task_class in TASK_CLASSES else "chat"), load_catalog(home)
    st = cat["models"].setdefault(model, {"id": model, "tools": None, "stats": {}}).setdefault("stats", {}).setdefault(
        cls, {"runs": 0, "ok": 0, "tok_sum": 0, "tok_n": 0, "sec_sum": 0.0, "sec_n": 0})
    if judged: st["runs"], st["ok"] = int(st.get("runs") or 0) + 1, int(st.get("ok") or 0) + int(bool(ok))
    if tokens: st["tok_sum"], st["tok_n"] = int(st.get("tok_sum") or 0) + int(tokens), int(st.get("tok_n") or 0) + 1
    if secs: st["sec_sum"], st["sec_n"] = float(st.get("sec_sum") or 0.0) + float(secs), int(st.get("sec_n") or 0) + 1
    save_catalog(cat, home); return cat

def describe(home: Path | None = None) -> str:
    cat = load_catalog(home)
    lines = [f"default: {cat['default']}  (use --model <id> or --model auto)"]
    for mid, info in sorted(cat["models"].items()):
        tools = "yes" if info.get("tools") is True else ("no" if info.get("tools") is False else "?")
        measured = [f"{cls} {int(st.get('ok') or 0)}/{int(st['runs'])}" + (f" tok~{int(tok)}" if (tok := _avg(st, "tok_sum", "tok_n")) != float("inf") else "")
                    for cls in TASK_CLASSES if isinstance((st := (info.get("stats") or {}).get(cls)), dict) and int(st.get("runs") or 0) > 0]
        ctx = f" ctx={info['ctx']}" if isinstance(info.get("ctx"), int) else ""
        lines.append(f"  {mid}  tools={tools}{ctx}  " + ("; ".join(measured) if measured else "unmeasured"))
    return "\n".join(lines)
