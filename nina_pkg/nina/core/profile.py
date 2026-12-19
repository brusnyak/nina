"""Harness profile: weak/mid/strong scaffolding tier from measured stats or model size."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path
from . import models

MIN_MEASURED_RUNS, MIN_RUNS_TO_UPGRADE = 8, 30
WEAK_BELOW, STRONG_ABOVE = 0.75, 0.93
_ORDER = ("weak", "mid", "strong")
_SIZE = re.compile(r"(?<![a-z0-9])e?(\d+(?:\.\d+)?)b(?![a-z])", re.I)
_ACTIVE = re.compile(r"-a(\d+(?:\.\d+)?)b", re.I)


@dataclass(frozen=True)
class Profile:
    tier: str = "mid"; plan_min_words: int = 18; step_scale: float = 1.0; token_scale: float = 1.0
    checkpoint_frac: float = 0.5; repeat_limit: int = 2; stall_warn: int = 3; stall_stop: int = 5
    compact_budget: int = 20000; no_progress_limit: int = 8


TIERS = {
    "weak": Profile("weak", 12, 0.75, 0.75, 0.4, 1, 2, 4, 14000, 6),
    "mid": Profile("mid"),
    "strong": Profile("strong", 30, 1.25, 1.5, 0.6, 3, 4, 7, 32000, 12),
}


def size_tier(model: str) -> str | None:
    if m := _ACTIVE.search(model or ""):
        n = float(m.group(1))
        return "weak" if n <= 5 else "mid" if n <= 20 else "strong"
    if not (nums := [float(x) for x in _SIZE.findall(model or "")]):
        return None
    n = max(nums)
    return "weak" if n <= 14 else "mid" if n <= 70 else "strong"


def measured_tier(model: str, home: Path | None) -> tuple[str, int] | None:
    info = (models.load_catalog(home).get("models") or {}).get(model) or {}
    stats = [st for st in (info.get("stats") or {}).values() if isinstance(st, dict)]
    runs, ok = sum(int(st.get("runs") or 0) for st in stats), sum(int(st.get("ok") or 0) for st in stats)
    if runs < MIN_MEASURED_RUNS:
        return None
    rate = ok / runs
    return ("weak" if rate < WEAK_BELOW else "strong" if rate >= STRONG_ABOVE else "mid"), runs


def profile_for(model: str, home: Path | None = None, override: str | None = None) -> Profile:
    if override in TIERS:
        return TIERS[override]
    prior, got = size_tier(model), measured_tier(model, home)
    if got is None:
        return TIERS[prior or "mid"]
    tier, runs = got
    if prior and _ORDER.index(tier) > _ORDER.index(prior) and runs < MIN_RUNS_TO_UPGRADE:
        tier = prior
    return TIERS[tier]


def with_changes(p: Profile, **kw: object) -> Profile:
    return replace(p, **kw)


def planner_decision(prompt: str, profile: Profile) -> tuple[bool, str]:
    p = (prompt or "").strip()
    if not p: return False, "empty request"
    if profile.tier == "strong": return False, "strong tier"
    if re.match(r"^(hi|hello|hey|ping|thanks|thank you|status|what is|who is|when was|define)\b", p, re.I) and len(p.split()) <= 16:
        return False, "direct factual or conversational turn"
    if re.search(r"[\w/-]+\.[a-zA-Z]{1,6}\b|\btest_\w+", p) and not re.search(r"\b(migrate|redesign|architecture|across|and then)\b", p, re.I):
        return False, "bounded file or test"
    if re.search(r"\b(then|migrate|redesign|architecture|across|integrate|refactor)\b", p, re.I):
        return True, "ambiguous multi-phase work"
    if len(p.split()) < profile.plan_min_words:
        return False, "short precise request"
    broad = bool(re.search(r"\b(project|system|sources|investigate|research|workflow|compare)\b", p, re.I))
    return broad, "broad investigation" if broad else "precise request without multiple phases"
