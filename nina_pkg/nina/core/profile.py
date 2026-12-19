"""Harness profile: how much scaffolding the loop applies for a given model.

A weak model gets more structure (earlier plan, earlier checkpoint, stricter repeat guard, smaller budgets);
a strong model is trusted with fewer interruptions. The tier comes from measured results when there are enough
runs (models.json), else from the model's size in its id, else 'mid'. Knob values are starting points to be
tuned against the bench, not facts: see docs/research/nina-adaptive-harness.md."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

from . import models

MIN_MEASURED_RUNS = 8
MIN_RUNS_TO_UPGRADE = 30  # a few easy passes must not lift a small model past its size prior
_ORDER = ("weak", "mid", "strong")
WEAK_BELOW, STRONG_ABOVE = 0.75, 0.93


@dataclass(frozen=True)
class Profile:
    tier: str = "mid"
    plan_min_words: int = 18
    step_scale: float = 1.0
    token_scale: float = 1.0
    checkpoint_frac: float = 0.5
    repeat_limit: int = 2
    stall_warn: int = 3
    stall_stop: int = 5
    compact_budget: int = 20000
    no_progress_limit: int = 8


TIERS = {
    "weak": Profile("weak", plan_min_words=12, step_scale=0.75, token_scale=0.75, checkpoint_frac=0.4,
                    repeat_limit=1, stall_warn=2, stall_stop=4, compact_budget=14000, no_progress_limit=6),
    "mid": Profile("mid"),
    "strong": Profile("strong", plan_min_words=30, step_scale=1.25, token_scale=1.5, checkpoint_frac=0.6,
                      repeat_limit=3, stall_warn=4, stall_stop=7, compact_budget=32000, no_progress_limit=12),
}
_SIZE = re.compile(r"(?<![a-z0-9])e?(\d+(?:\.\d+)?)b(?![a-z])", re.I)  # also the "e4b" (effective 4B) convention


_ACTIVE = re.compile(r"-a(\d+(?:\.\d+)?)b", re.I)


def size_tier(model: str) -> str | None:
    """Tier from the id. Mixture-of-experts ids ('...-30b-a3b') are judged by ACTIVE parameters (<=5B weak, <=20B mid,
    more strong); dense ids by total (<=14B weak, <=70B mid, more strong). None when no size is named."""
    m = _ACTIVE.search(model or "")
    if m:
        n = float(m.group(1))
        return "weak" if n <= 5 else "mid" if n <= 20 else "strong"
    nums = [float(x) for x in _SIZE.findall(model or "")]
    if not nums:
        return None
    n = max(nums)
    return "weak" if n <= 14 else "mid" if n <= 70 else "strong"


def measured_tier(model: str, home: Path | None) -> tuple[str, int] | None:
    info = (models.load_catalog(home).get("models") or {}).get(model) or {}
    runs = ok = 0
    for st in (info.get("stats") or {}).values():
        if isinstance(st, dict):
            runs += int(st.get("runs") or 0)
            ok += int(st.get("ok") or 0)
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
        tier = prior  # failures downgrade at once; upgrades need real evidence
    return TIERS[tier]


def with_changes(p: Profile, **kw: object) -> Profile:
    return replace(p, **kw)


def planner_decision(prompt: str, profile: Profile) -> tuple[bool, str]:
    if profile.tier == "strong":
        return False, "strong tier"
    if re.search(r"[\w/-]+\.[a-zA-Z]{1,6}\b|\btest_\w+", prompt):
        return False, "bounded file or test"
    phases = re.search(r"\b(then|migrate|redesign|architecture|across|integrate)\b", prompt, re.I)
    if phases:
        return True, "ambiguous multi-phase work"
    if len(prompt.split()) < profile.plan_min_words:
        return False, "short precise request"
    broad = bool(re.search(r"\b(project|system|sources|investigate|research|workflow)\b", prompt, re.I))
    return broad, "broad investigation" if broad else "precise request without multiple phases"
