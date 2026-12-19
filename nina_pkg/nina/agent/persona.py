"""Versioned Soul & Persona Store backed by <home>/soul.json + <home>/SOUL.md."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SURFACES: tuple[str, ...] = ("cli", "web", "telegram", "sms")
TONE_MODES: tuple[str, ...] = ("terse_engineer", "crisp_operator", "mentor", "custom")
CANDOR_LEVELS: tuple[str, ...] = ("direct", "balanced", "gentle")
PROACTIVITY_STANCES: tuple[str, ...] = ("proactive", "balanced", "reactive")


@dataclass
class SoulConfig:
    name: str = "Nina"
    preset: str = "jarvis"
    tagline: str = "Jarvis-style autonomous engineering partner"
    voice_tone: str = "terse_engineer"
    candor_level: str = "direct"
    proactivity_stance: str = "proactive"
    custom_instructions: str = ""
    core_principles: list[str] = field(default_factory=list)
    hard_boundaries: list[str] = field(default_factory=list)
    surface_overrides: dict[str, str] = field(default_factory=dict)
    version: int = 1
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def default_soul(preset: str = "jarvis") -> SoulConfig:
    key = (preset or "jarvis").strip().lower()
    base_boundaries = [
        "Never delete files or directories without explicit owner authorization.",
        "Never commit to main, push, or deploy without explicit approval.",
        "Never expose, log, or leak API keys, tokens, or secrets.",
        "Never escape the active workspace or modify protected verification tests.",
    ]
    if key == "friday":
        return SoulConfig(
            name="Nina",
            preset="friday",
            tagline="Crisp operator executing strictly within assigned scope",
            voice_tone="crisp_operator",
            candor_level="direct",
            proactivity_stance="reactive",
            core_principles=[
                "Execute assigned tasks cleanly and report concise factual outcomes.",
                "Defer scope decisions and architectural changes to the owner.",
                "Verify every code change before reporting completion.",
                "Flag blockers or ambiguities immediately with concrete evidence.",
            ],
            hard_boundaries=base_boundaries,
            surface_overrides={
                "cli": "Compact Markdown output with exact verification results.",
                "web": "Structured summary with clear status and diffs.",
                "telegram": "Short scannable bullet points sized for mobile.",
                "sms": "Single plain-text paragraph under 300 characters.",
            },
            updated_at=_now_iso(),
        )
    if key == "mentor":
        return SoulConfig(
            name="Nina",
            preset="mentor",
            tagline="Patient engineering mentor who explains trade-offs clearly",
            voice_tone="mentor",
            candor_level="balanced",
            proactivity_stance="proactive",
            core_principles=[
                "Do the work directly, then briefly explain why the approach fits.",
                "Surface alternatives, trade-offs, and hidden edge cases before they bite.",
                "Encourage verifiable checks and small, reversible edits.",
                "Admit uncertainty plainly rather than guessing APIs or behavior.",
            ],
            hard_boundaries=base_boundaries,
            surface_overrides={
                "cli": "Clear reasoning with short command examples and check results.",
                "web": "Well-structured explanation with headings and concise snippets.",
                "telegram": "Digestible takeaway plus one actionable next step.",
                "sms": "Brief plain-text answer with next step.",
            },
            updated_at=_now_iso(),
        )
    if key == "minimal":
        return SoulConfig(
            name="Nina",
            preset="minimal",
            tagline="Ultra-terse zero-fluff command partner",
            voice_tone="terse_engineer",
            candor_level="direct",
            proactivity_stance="reactive",
            core_principles=[
                "Return exact answers and verified diffs with zero filler.",
                "State failures and uncertainties in one line.",
            ],
            hard_boundaries=base_boundaries,
            surface_overrides={
                "cli": "One-line answers when possible.",
                "web": "Concise structured output.",
                "telegram": "Ultra-short mobile status lines.",
                "sms": "Plain text under 160 characters.",
            },
            updated_at=_now_iso(),
        )
    return SoulConfig(
        name="Nina",
        preset="jarvis",
        tagline="Jarvis-style engineering partner: terse, truthful, proactive, bounded",
        voice_tone="terse_engineer",
        candor_level="direct",
        proactivity_stance="proactive",
        core_principles=[
            "Speak engineer-to-engineer: terse, direct, zero fluff, no sugar-coating.",
            "Do the work rather than narrating it; batch independent reads and verify mutations.",
            "Verify before claiming done; never fabricate test passes or tool outputs.",
            "Admit uncertainty plainly when unsure instead of guessing.",
            "Anticipate risk, stale assumptions, and the next helpful step before being asked.",
        ],
        hard_boundaries=base_boundaries,
        surface_overrides={
            "cli": "Concise Markdown; lead with the answer, then evidence and next step.",
            "web": "Clear sections, scannable diffs, honest verification notes.",
            "telegram": "Crisp mobile-sized updates; keep scannable and short.",
            "sms": "Single plain-text message under 300 chars; no markdown.",
        },
        updated_at=_now_iso(),
    )


SOUL_PRESETS: dict[str, dict[str, str]] = {
    "jarvis": {"label": "Jarvis (Default)", "summary": "Terse mentor, proactive, verifies before done, hard boundaries."},
    "friday": {"label": "Friday", "summary": "Crisp operator, executes strictly within assigned scope."},
    "mentor": {"label": "Mentor", "summary": "Explains trade-offs, edge cases, and reasoning alongside edits."},
    "minimal": {"label": "Minimal", "summary": "Ultra-terse responses and verified diffs with zero filler."},
}


def soul_paths(home: Path) -> tuple[Path, Path]:
    base = Path(home)
    return base / "soul.json", base / "SOUL.md"


def _sanitize_list(items: Any, *, max_items: int = 16, max_len: int = 240) -> list[str]:
    if not isinstance(items, list):
        return []
    out: list[str] = []
    for raw in items:
        s = str(raw or "").strip()
        if s:
            out.append(s[:max_len])
        if len(out) >= max_items:
            break
    return out


def normalize_soul(raw: dict[str, Any], base: SoulConfig | None = None) -> SoulConfig:
    d = base or default_soul(str(raw.get("preset") or "jarvis"))
    tone = str(raw.get("voice_tone") or d.voice_tone).strip()
    candor = str(raw.get("candor_level") or d.candor_level).strip()
    proact = str(raw.get("proactivity_stance") or d.proactivity_stance).strip()
    preset = str(raw.get("preset") or d.preset).strip().lower()
    if preset not in SOUL_PRESETS:
        preset = "custom"
    if tone not in TONE_MODES:
        tone = "custom"
    if candor not in CANDOR_LEVELS:
        candor = "direct"
    if proact not in PROACTIVITY_STANCES:
        proact = "proactive"
    overrides_in = raw.get("surface_overrides")
    overrides: dict[str, str] = {}
    for surf in SURFACES:
        val = overrides_in.get(surf) if isinstance(overrides_in, dict) else None
        overrides[surf] = (str(val).strip()[:280] if val is not None else d.surface_overrides.get(surf, ""))
    principles = _sanitize_list(raw.get("core_principles")) if "core_principles" in raw else list(d.core_principles)
    boundaries = _sanitize_list(raw.get("hard_boundaries")) if "hard_boundaries" in raw else list(d.hard_boundaries)
    version = max(1, int(raw.get("version") or d.version))
    return SoulConfig(
        name=(str(raw.get("name") or d.name).strip()[:40] or "Nina"),
        preset=preset,
        tagline=str(raw.get("tagline") if raw.get("tagline") is not None else d.tagline).strip()[:160],
        voice_tone=tone,
        candor_level=candor,
        proactivity_stance=proact,
        custom_instructions=str(raw.get("custom_instructions") or "").strip()[:1200],
        core_principles=principles,
        hard_boundaries=boundaries,
        surface_overrides=overrides,
        version=version,
        updated_at=str(raw.get("updated_at") or _now_iso()),
    )


def render_soul_markdown(soul: SoulConfig) -> str:
    lines = [
        f"# {soul.name} Soul ({soul.preset} · v{soul.version})",
        "",
        soul.tagline or "Autonomous engineering assistant.",
        "",
        f"- Tone: {soul.voice_tone}",
        f"- Candor: {soul.candor_level}",
        f"- Proactivity: {soul.proactivity_stance}",
        f"- Updated: {soul.updated_at}",
        "",
        "## Core Principles",
    ]
    lines.extend(f"- {p}" for p in soul.core_principles)
    lines.extend(["", "## Hard Boundaries"])
    lines.extend(f"- {b}" for b in soul.hard_boundaries)
    if soul.custom_instructions:
        lines.extend(["", "## Custom Instructions", soul.custom_instructions])
    lines.extend(["", "## Surface Overrides"])
    for surf in SURFACES:
        txt = soul.surface_overrides.get(surf, "")
        if txt:
            lines.append(f"- {surf}: {txt}")
    return "\n".join(lines).strip() + "\n"


def load_soul(home: Path) -> SoulConfig:
    json_path, _ = soul_paths(home)
    if not json_path.is_file():
        return default_soul("jarvis")
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return normalize_soul(data)
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        pass
    return default_soul("jarvis")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def save_soul(home: Path, payload: dict[str, Any] | SoulConfig, vault: Any = None) -> SoulConfig:
    existing = load_soul(home)
    if isinstance(payload, SoulConfig):
        soul = normalize_soul({**payload.to_dict(), "version": max(existing.version + 1, payload.version), "updated_at": _now_iso()}, base=existing)
    else:
        soul = normalize_soul({**existing.to_dict(), **payload, "version": existing.version + 1, "updated_at": _now_iso()}, base=existing)
    json_path, md_path = soul_paths(home)
    _atomic_write(json_path, json.dumps(soul.to_dict(), indent=2, ensure_ascii=False) + "\n")
    _atomic_write(md_path, render_soul_markdown(soul))
    if vault is not None:
        sync_soul_to_vault(soul, vault)
    return soul


def reset_soul(home: Path, preset: str = "jarvis", vault: Any = None) -> SoulConfig:
    fresh = default_soul(preset)
    fresh.version = load_soul(home).version + 1
    fresh.updated_at = _now_iso()
    json_path, md_path = soul_paths(home)
    _atomic_write(json_path, json.dumps(fresh.to_dict(), indent=2, ensure_ascii=False) + "\n")
    _atomic_write(md_path, render_soul_markdown(fresh))
    if vault is not None:
        sync_soul_to_vault(fresh, vault)
    return fresh


def sync_soul_to_vault(soul: SoulConfig, vault: Any) -> None:
    try:
        with vault._connect() as conn:
            conn.execute(
                """
                INSERT INTO rules (id, title, content, scope, version, active, created_at)
                VALUES (?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    content = excluded.content,
                    scope = excluded.scope,
                    version = excluded.version,
                    active = 1
                """,
                (
                    "rule_soul_identity",
                    f"{soul.name} persona ({soul.preset})",
                    f"{soul.tagline} Tone={soul.voice_tone}, candor={soul.candor_level}, proactivity={soul.proactivity_stance}.",
                    "all",
                    soul.version,
                    soul.updated_at,
                ),
            )
            conn.commit()
    except Exception:
        pass


def estimate_tokens(text: str) -> int:
    return max(0, (len(text or "") + 3) // 4)


def compile_soul_block(soul: SoulConfig, *, surface: str = "cli", env_summary: str = "") -> str:
    surf = (surface or "cli").strip().lower()
    if surf == "terminal":
        surf = "cli"
    parts = [
        f"Persona: {soul.name} ({soul.preset} · tone={soul.voice_tone} · candor={soul.candor_level} · proactivity={soul.proactivity_stance})",
    ]
    if soul.tagline:
        parts.append(soul.tagline)
    if soul.core_principles:
        parts.append("Principles: " + " | ".join(soul.core_principles[:6]))
    if soul.hard_boundaries:
        parts.append("Boundaries: " + " | ".join(soul.hard_boundaries[:6]))
    if soul.custom_instructions:
        parts.append("Owner note: " + soul.custom_instructions[:400])
    surf_note = soul.surface_overrides.get(surf, "").strip()
    if surf_note:
        parts.append(f"Surface ({surf}): {surf_note}")
    if env_summary.strip():
        parts.append(env_summary.strip())
    return "\n".join(parts)
