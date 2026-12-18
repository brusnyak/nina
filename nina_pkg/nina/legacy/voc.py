"""Rational Value-of-Computation (VOC) router for model tiering and stopping criteria."""
from __future__ import annotations

from dataclasses import dataclass

from ..config import NinaConfig
from .providers import resolve_model
from ..vault import NinaVault

MUTATION_KEYWORDS = (
    "write",
    "patch",
    "edit",
    "update",
    "refactor",
    "create",
    "delete",
    "fix",
    "implement",
    "add ",
    "build",
    "modify",
    "rewrite",
)

DEEP_KEYWORDS = (
    "architect",
    "design",
    "debug",
    "root cause",
    "benchmark",
    "compare",
    "audit",
    "evolve",
    "analyze",
    "research",
    "delegate",
    "foundation",
    "security",
)


@dataclass
class VocDecision:
    tier: str
    thinking_level: str
    provider: str
    model: str
    voc_score: float
    ambiguity: float
    mutation_risk: float
    skill_match_score: float
    matched_skill_name: str | None
    rationale: str


def compute_voc_decision(prompt: str, cfg: NinaConfig, vault: NinaVault) -> VocDecision:
    lower = prompt.lower()
    words = [w for w in prompt.strip().split() if w]

    mutation_risk = 0.85 if any(kw in lower for kw in MUTATION_KEYWORDS) else 0.15
    complexity = 0.78 if any(kw in lower for kw in DEEP_KEYWORDS) else min(0.65, len(words) / 55.0)
    ambiguity = (
        0.65
        if (("?" in prompt and len(words) < 7) or "better" in lower or "suggest" in lower)
        else 0.25
    )

    skill, skill_score = vault.match_skill(prompt)
    failure_rate = vault.get_historical_failure_rate(prompt)

    expected_gain = 0.45 * complexity + 0.35 * ambiguity + 0.20 * failure_rate
    compute_cost = 0.28 + (0.12 if mutation_risk < 0.3 else 0.04)
    voc_score = round(expected_gain - compute_cost, 3)

    if skill and skill_score >= 0.85 and mutation_risk < 0.5:
        vault.record_skill_usage(skill["id"])
        model = resolve_model(cfg, thinking_level="low")
        return VocDecision(
            tier="skill_direct",
            thinking_level="low",
            provider=cfg.provider,
            model=model,
            voc_score=voc_score,
            ambiguity=ambiguity,
            mutation_risk=mutation_risk,
            skill_match_score=skill_score,
            matched_skill_name=skill["name"],
            rationale=f'Matched skill "{skill["name"]}" (score {skill_score}); tactical execution.',
        )

    if voc_score >= 0.22 or mutation_risk >= 0.7 or failure_rate >= 0.35:
        level = "xhigh" if (voc_score >= 0.45 and mutation_risk >= 0.7) else "high"
        model = resolve_model(cfg, thinking_level=level)
        rationale = (
            "State mutation detected; allocating deeper reasoning + verification gate."
            if mutation_risk >= 0.7
            else f"Positive VOC (+{voc_score}); deeper synthesis justifies compute."
        )
        return VocDecision(
            tier="deep_escalation",
            thinking_level=level,
            provider=cfg.provider,
            model=model,
            voc_score=voc_score,
            ambiguity=ambiguity,
            mutation_risk=mutation_risk,
            skill_match_score=skill_score,
            matched_skill_name=skill["name"] if skill else None,
            rationale=rationale,
        )

    model = resolve_model(cfg, thinking_level="low")
    return VocDecision(
        tier="bounded_tactical",
        thinking_level="low",
        provider=cfg.provider,
        model=model,
        voc_score=voc_score,
        ambiguity=ambiguity,
        mutation_risk=mutation_risk,
        skill_match_score=skill_score,
        matched_skill_name=skill["name"] if skill else None,
        rationale="Low ambiguity and read-only scope; bounded parallel pass.",
    )
