"""Model catalog and per-task routing. Model choice is part of the harness: measure, then route.

Catalog persisted at <home>/models.json (default ~/.nina/models.json).
Seed ids were read from the NIM /v1/models endpoint on 18 Dec 2026. `tools` is True only where our
bench has observed tool calls, False where tool calling is known absent, None while unmeasured.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

DEFAULT_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
CATALOG_VERSION = 1
MIN_RUNS = 1
TASK_CLASSES = ("chat", "explain", "edit", "fix", "plan")

# Conversational NIM models (embeddings, guards, video/OCR and classifiers excluded).
_SEED: dict[str, dict[str, Any]] = {
    "nvidia/nemotron-3.5-lightning-30b-a3b": {"tools": True},
    "nvidia/nemotron-3.5-super-vl-120b-a12b": {"tools": True},
    "nvidia/nemotron-3-ultra-550b-a55b": {},
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning": {},
    "nvidia/nemotron-3.5-bolt-e4b": {},
    "moonshotai/kimi-k3.1-pro": {},
    "minimaxai/minimax-m3.1-flash": {},
    "qwen/qwen4-35b-a3b": {},
    "z-ai/glm-5.3-flash": {},
    "stepfun-ai/step-5-preview": {},
    "thinkingmachines/inkling-2-mini": {},
    "thinkingmachines/inkling-2-small": {},
    "poolside/laguna-xs-2.1": {},
    "google/gemma-3-12b-it": {},
    "google/gemma-3-4b-it": {},
}

# Action words beat question words when both are present ("explain the bug" is understanding,
# but "fix the bug" is work; "how do I fix" is also work). Order is asserted by tests.
_FIX = re.compile(r"\b(fix|repair|debug|bug|broken|failing|fails|failure|error|traceback|pytest|regression)\b", re.I)
_EDIT = re.compile(r"\b(add|create|write|edit|change|modify|update|rename|move|refactor|implement|remove|delete|patch)\b", re.I)
_PLAN = re.compile(r"\b(plan|roadmap|design|architecture|spec|strategy|approach)\b", re.I)
_EXPLAIN = re.compile(r"\b(what|why|how|where|which|who|explain|describe|summari[sz]e|tell me about|show me|find|count|list)\b", re.I)


def classify_task(prompt: str) -> str:
    """Map a prompt to one of TASK_CLASSES with cheap keyword rules (no model call)."""
    p = (prompt or "").strip()
    if not p:
        return "chat"
    if _FIX.search(p):
        return "fix"
    if _PLAN.search(p):
        return "plan"
    if _EDIT.search(p):
        return "edit"
    if _EXPLAIN.search(p) or p.endswith("?"):
        return "explain"
    return "chat"


def catalog_path(home: Path | None = None) -> Path:
    base = Path(home) if home is not None else Path.home() / ".nina"
    return base / "models.json"


def _empty_catalog() -> dict[str, Any]:
    return {
        "version": CATALOG_VERSION,
        "default": DEFAULT_MODEL,
        "models": {mid: {"id": mid, "tools": meta.get("tools"), "stats": {}} for mid, meta in _SEED.items()},
    }


def load_catalog(home: Path | None = None) -> dict[str, Any]:
    """Load the catalog, tolerating a missing, corrupt or partial file."""
    base = _empty_catalog()
    p = catalog_path(home)
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
    except (OSError, json.JSONDecodeError):
        data = None
    if not isinstance(data, dict):
        return base
    for mid, info in (data.get("models") or {}).items():
        if not isinstance(mid, str) or not isinstance(info, dict):
            continue
        known = base["models"].get(mid, {"id": mid, "tools": None, "stats": {}})
        merged = {**known, **info, "id": mid}
        if not isinstance(merged.get("stats"), dict):
            merged["stats"] = {}
        base["models"][mid] = merged
    if isinstance(data.get("default"), str) and data["default"]:
        base["default"] = data["default"]
    return base


def save_catalog(catalog: dict[str, Any], home: Path | None = None) -> Path:
    p = catalog_path(home)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(catalog, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(p)
    return p


def _rate(st: dict[str, Any]) -> float:
    runs = int(st.get("runs") or 0)
    return (int(st.get("ok") or 0) / runs) if runs > 0 else -1.0


def _avg(st: dict[str, Any], total: str, count: str) -> float:
    n = int(st.get(count) or 0)
    return (float(st.get(total) or 0.0) / n) if n > 0 else float("inf")


def _combined(stats: dict[str, Any]) -> dict[str, Any]:
    out = {"runs": 0, "ok": 0, "tok_sum": 0, "tok_n": 0, "sec_sum": 0.0, "sec_n": 0}
    for st in stats.values():
        if not isinstance(st, dict):
            continue
        for k in ("runs", "ok", "tok_sum", "tok_n"):
            out[k] += int(st.get(k) or 0)
        out["sec_sum"] += float(st.get("sec_sum") or 0.0)
        out["sec_n"] += int(st.get("sec_n") or 0)
    return out


def _rank(models: dict[str, Any], pick) -> str | None:
    scored: list[tuple[float, float, float, str]] = []
    for mid, info in models.items():
        if info.get("tools") is False:
            continue
        st = pick(info.get("stats") or {})
        if not st or int(st.get("runs") or 0) < MIN_RUNS:
            continue
        # higher pass rate first, then fewer tokens, then faster; id as deterministic tiebreak
        scored.append((_rate(st), -_avg(st, "tok_sum", "tok_n"), -_avg(st, "sec_sum", "sec_n"), mid))
    if not scored:
        return None
    scored.sort(reverse=True)
    return scored[0][3]


def best_for(catalog: dict[str, Any], task_class: str) -> str | None:
    models = catalog.get("models") or {}
    winner = _rank(models, lambda stats: stats.get(task_class))
    if winner:
        return winner
    return _rank(models, _combined)


def choose_model(*, prompt: str = "", home: Path | None = None, requested: str | None = None,
                 task_class: str | None = None) -> str:
    """Explicit model id wins; 'auto'/None routes to the best measured model for the task class."""
    req = (requested or "").strip()
    if req and req.lower() != "auto":
        return req
    cls = task_class or classify_task(prompt)
    cat = load_catalog(home)
    return best_for(cat, cls) or cat.get("default") or DEFAULT_MODEL


def record(home: Path | None, model: str, task_class: str, ok: bool, tokens: int = 0, secs: float = 0.0,
           judged: bool = True) -> dict[str, Any]:
    """Add one measured outcome and persist it. Used by the CLI and by bench calibration.
    judged=False (an answer nobody verified) records cost only: it must not move pass rates or tiers."""
    if task_class not in TASK_CLASSES:
        task_class = "chat"
    cat = load_catalog(home)
    info = cat["models"].setdefault(model, {"id": model, "tools": None, "stats": {}})
    stats = info.setdefault("stats", {})
    st = stats.setdefault(task_class, {"runs": 0, "ok": 0, "tok_sum": 0, "tok_n": 0, "sec_sum": 0.0, "sec_n": 0})
    if judged:
        st["runs"] = int(st.get("runs") or 0) + 1
        st["ok"] = int(st.get("ok") or 0) + (1 if ok else 0)
    if tokens:
        st["tok_sum"] = int(st.get("tok_sum") or 0) + int(tokens)
        st["tok_n"] = int(st.get("tok_n") or 0) + 1
    if secs:
        st["sec_sum"] = float(st.get("sec_sum") or 0.0) + float(secs)
        st["sec_n"] = int(st.get("sec_n") or 0) + 1
    save_catalog(cat, home)
    return cat


def describe(home: Path | None = None) -> str:
    cat = load_catalog(home)
    lines = [f"default: {cat['default']}  (use --model <id> or --model auto)"]
    for mid in sorted(cat["models"]):
        info = cat["models"][mid]
        tools = "yes" if info.get("tools") is True else ("no" if info.get("tools") is False else "?")
        measured = []
        for cls in TASK_CLASSES:
            st = (info.get("stats") or {}).get(cls)
            if isinstance(st, dict) and int(st.get("runs") or 0) > 0:
                tok = _avg(st, "tok_sum", "tok_n")
                toks = f" tok~{int(tok)}" if tok != float("inf") else ""
                measured.append(f"{cls} {int(st.get('ok') or 0)}/{int(st['runs'])}{toks}")
        lines.append(f"  {mid}  tools={tools}  " + ("; ".join(measured) if measured else "unmeasured"))
    return "\n".join(lines)
