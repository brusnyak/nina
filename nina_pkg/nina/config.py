"""Hermes-style BYOK configuration: separates secrets (~/.nina/.env) from routing (~/.nina/config.yaml)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def get_nina_home() -> Path:
    return Path(os.environ.get("NINA_HOME", str(Path.home() / ".nina"))).expanduser()


def get_env_path() -> Path:
    return get_nina_home() / ".env"


def get_config_path() -> Path:
    return get_nina_home() / "config.yaml"


NINA_HOME = get_nina_home()
ENV_PATH = get_env_path()
CONFIG_PATH = get_config_path()

PROVIDER_DEFAULTS: dict[str, dict[str, Any]] = {
    "nim": {
        "env_key": "NVIDIA_API_KEY",
        "alt_env_keys": ("NIM_API_KEY",),
        "base_url": "https://integrate.api.nvidia.com/v1",
        "models_url": "https://integrate.api.nvidia.com/v1/models",
        "tier_models": {
            "low": "nvidia/nemotron-3.5-lightning-30b-a3b",
            "high": "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "xhigh": "nvidia/nemotron-3-ultra-550b-a55b",
        },
    },
    "gemini": {
        "env_key": "GEMINI_API_KEY",
        "alt_env_keys": ("GOOGLE_API_KEY",),
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "models_url": "https://generativelanguage.googleapis.com/v1beta/models",
        "embedding_model": "gemini-embedding-2",
        "tier_models": {
            "low": "gemini-helium",
            "high": "gemini-4-hydrogen",
            "xhigh": "gemini-4-neon",
        },
    },
    "openrouter": {
        "env_key": "OPENROUTER_API_KEY",
        "alt_env_keys": (),
        "base_url": "https://openrouter.ai/api/v1",
        "models_url": "https://openrouter.ai/api/v1/models",
        "tier_models": {},
    },
    "litellm": {
        "env_key": "LITELLM_API_KEY",
        "alt_env_keys": ("OPENAI_API_KEY",),
        "base_url": "http://localhost:4000/v1",
        "models_url": "http://localhost:4000/v1/models",
        "tier_models": {},
    },
    "anthropic": {
        "env_key": "ANTHROPIC_API_KEY",
        "alt_env_keys": (),
        "base_url": "https://api.anthropic.com/v1",
        "models_url": "https://api.anthropic.com/v1/models",
        "tier_models": {
            "low": "anthropic/claude-haiku-4-5",
            "high": "anthropic/claude-sonnet-4-5",
            "xhigh": "anthropic/claude-opus-4-5",
        },
    },
    "openai_compatible": {
        "env_key": "OPENAI_API_KEY",
        "alt_env_keys": (),
        "base_url": "http://localhost:11434/v1",
        "models_url": "http://localhost:11434/v1/models",
        "tier_models": {},
    },
}


APPROVAL_MODES: tuple[str, ...] = ("auto", "prompt", "plan")


def normalize_approval_mode(value: str | None) -> str:
    raw = (value or "auto").strip().lower()
    if raw in {"prompt", "ask", "confirm"}:
        return "prompt"
    if raw in {"plan", "readonly", "read-only"}:
        return "plan"
    return "auto"


@dataclass
class NinaConfig:
    provider: str = "nim"
    model: str = ""
    base_url: str = ""
    server_url: str = "http://localhost:3000"
    update_source: str = ""
    workdir: str = ""
    theme: str = "night"
    approval_mode: str = "auto"
    org_default_budget: int = 12000
    evi_threshold: float = 0.45
    max_steps: int = 16
    extra: dict[str, Any] = field(default_factory=dict)

    def resolved_workdir(self) -> Path:
        raw = self.workdir.strip() or os.environ.get("NINA_WORKDIR", "").strip()
        if raw:
            return Path(raw).expanduser().resolve()
        return Path.cwd().resolve()


def ensure_nina_home() -> Path:
    home = get_nina_home()
    home.mkdir(parents=True, exist_ok=True)
    return home


_FILE_POPULATED: dict[str, str] = {}


def load_env_file(path: Path | None = None, *, populate_os: bool = True) -> dict[str, str]:
    target = path or get_env_path()
    values: dict[str, str] = {}
    if not target.exists() or not target.is_file():
        return values
    for raw in target.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k:
            values[k] = v
            if populate_os and v and k not in os.environ:
                os.environ[k] = v
                _FILE_POPULATED[k] = v
    return values


def load_env_layers() -> None:
    """Load secrets with precedence: shell env > ~/.nina/.env > workspace .env."""
    load_env_file(get_env_path(), populate_os=True)
    cwd = Path.cwd().resolve()
    for candidate in (cwd / ".env", cwd.parent / ".env"):
        if candidate.exists() and candidate.is_file():
            load_env_file(candidate, populate_os=True)


def save_env_key(key: str, value: str, path: Path | None = None) -> None:
    ensure_nina_home()
    target = path or get_env_path()
    existing = load_env_file(target, populate_os=False)
    clean_key = key.strip()
    clean_val = value.strip()
    existing[clean_key] = clean_val
    lines = [f'{k}="{v}"' for k, v in sorted(existing.items())]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    os.environ[clean_key] = clean_val
    _FILE_POPULATED.pop(clean_key, None)


def _coerce_scalar(val: str) -> Any:
    raw = val.strip()
    if raw == "":
        return ""
    if (raw.startswith("[") and raw.endswith("]")) or (raw.startswith("{") and raw.endswith("}")):
        import json

        try:
            return json.loads(raw)
        except Exception:
            pass
    unquoted = raw.strip('"').strip("'")
    if unquoted == "":
        return ""
    if unquoted.lower() in {"true", "yes"}:
        return True
    if unquoted.lower() in {"false", "no"}:
        return False
    try:
        if "." in unquoted:
            return float(unquoted)
        return int(unquoted)
    except ValueError:
        return unquoted


def _parse_simple_yaml(text: str) -> dict[str, Any]:
    try:
        import yaml  # type: ignore

        loaded = yaml.safe_load(text)
        return loaded if isinstance(loaded, dict) else {}
    except ImportError:
        pass

    lines: list[tuple[int, str]] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        lines.append((indent, stripped))

    def _is_seq_item(s: str) -> bool:
        return s == "-" or s.startswith("- ")

    def _split_kv(s: str) -> tuple[str, str] | None:
        in_quote: str | None = None
        for idx, ch in enumerate(s):
            if ch in ('"', "'"):
                if in_quote == ch:
                    in_quote = None
                elif in_quote is None:
                    in_quote = ch
            elif ch == ":" and in_quote is None:
                if idx + 1 == len(s) or s[idx + 1] == " ":
                    return s[:idx].strip().strip('"').strip("'"), s[idx + 1 :].strip()
        return None

    def _parse_block(pos: int, min_indent: int) -> tuple[Any, int]:
        if pos >= len(lines):
            return {}, pos
        base_indent, first = lines[pos]
        if base_indent < min_indent:
            return {}, pos
        if _is_seq_item(first):
            return _parse_seq(pos, base_indent)
        return _parse_map(pos, base_indent)

    def _parse_seq(pos: int, seq_indent: int) -> tuple[list[Any], int]:
        items: list[Any] = []
        while pos < len(lines):
            indent, s = lines[pos]
            if indent < seq_indent or indent != seq_indent or not _is_seq_item(s):
                break
            rest = s[1:].lstrip()
            pos += 1
            if not rest:
                if pos < len(lines) and lines[pos][0] > seq_indent:
                    val, pos = _parse_block(pos, seq_indent + 1)
                else:
                    val = None
                items.append(val)
                continue
            kv = _split_kv(rest)
            if kv is not None:
                item: dict[str, Any] = {}
                k, v_raw = kv
                if v_raw == "":
                    if pos < len(lines) and lines[pos][0] > seq_indent + 2:
                        item[k], pos = _parse_block(pos, seq_indent + 3)
                    else:
                        item[k] = {}
                else:
                    item[k] = _coerce_scalar(v_raw)
                if pos < len(lines) and lines[pos][0] > seq_indent and not _is_seq_item(lines[pos][1]):
                    extra_map, pos = _parse_map(pos, lines[pos][0])
                    item.update(extra_map)
                items.append(item)
            else:
                items.append(_coerce_scalar(rest))
        return items, pos

    def _parse_map(pos: int, map_indent: int) -> tuple[dict[str, Any], int]:
        out: dict[str, Any] = {}
        while pos < len(lines):
            indent, s = lines[pos]
            if indent < map_indent or _is_seq_item(s):
                break
            if indent > map_indent:
                pos += 1
                continue
            kv = _split_kv(s)
            pos += 1
            if kv is None:
                continue
            k, v_raw = kv
            if v_raw == "":
                if pos < len(lines) and (
                    lines[pos][0] > map_indent
                    or (lines[pos][0] == map_indent and _is_seq_item(lines[pos][1]))
                ):
                    out[k], pos = _parse_block(pos, lines[pos][0])
                else:
                    out[k] = {}
            else:
                out[k] = _coerce_scalar(v_raw)
        return out, pos

    parsed, _ = _parse_map(0, lines[0][0]) if lines else ({}, 0)
    return parsed



def _detect_default_provider() -> str:
    if get_api_key_for_provider("nim"):
        return "nim"
    if get_api_key_for_provider("gemini"):
        return "gemini"
    if get_api_key_for_provider("openrouter"):
        return "openrouter"
    return "nim"


def load_config(path: Path | None = None) -> NinaConfig:
    load_env_layers()
    cfg_path = path or get_config_path()
    if not cfg_path.exists():
        return NinaConfig(
            provider=_detect_default_provider(),
            server_url=os.environ.get("NINA_SERVER_URL", "http://localhost:3000"),
            update_source=os.environ.get("NINA_UPDATE_SOURCE", ""),
            workdir=os.environ.get("NINA_WORKDIR", ""),
            approval_mode=normalize_approval_mode(os.environ.get("NINA_APPROVAL_MODE", "auto")),
        )
    data = _parse_simple_yaml(cfg_path.read_text(encoding="utf-8"))
    model_block = data.get("model", {}) if isinstance(data.get("model"), dict) else {}
    org_block = data.get("org", {}) if isinstance(data.get("org"), dict) else {}
    sync_block = data.get("sync", {}) if isinstance(data.get("sync"), dict) else {}

    def _str(val: Any, default: str = "") -> str:
        if val is None or isinstance(val, (dict, list)):
            return default
        return str(val)

    return NinaConfig(
        provider=_str(model_block.get("provider", data.get("provider")), _detect_default_provider()),
        model=_str(model_block.get("default", data.get("model")), ""),
        base_url=_str(model_block.get("base_url", data.get("base_url")), ""),
        server_url=_str(sync_block.get("server_url", os.environ.get("NINA_SERVER_URL", "http://localhost:3000"))),
        update_source=_str(
            sync_block.get("update_source", data.get("update_source", os.environ.get("NINA_UPDATE_SOURCE", "")))
        ),
        workdir=_str(data.get("workdir", os.environ.get("NINA_WORKDIR", ""))),
        theme=_str(data.get("theme", os.environ.get("NINA_THEME", "night")), "night"),
        approval_mode=normalize_approval_mode(
            _str(data.get("approval_mode", os.environ.get("NINA_APPROVAL_MODE", "auto")), "auto")
        ),
        org_default_budget=int(org_block.get("default_budget", 12000)),
        evi_threshold=float(data.get("evi_threshold", 0.45)),
        max_steps=int(data.get("max_steps", 16)),
        extra=data,
    )


def _dump_yaml_block(key: str, val: Any, indent: int = 0) -> list[str]:
    import json

    pad = " " * indent
    if isinstance(val, dict):
        lines = [f"{pad}{key}:"]
        for k, v in val.items():
            lines.extend(_dump_yaml_block(str(k), v, indent + 2))
        return lines
    if isinstance(val, list):
        return [f"{pad}{key}: {json.dumps(val)}"]
    if isinstance(val, bool):
        return [f"{pad}{key}: {'true' if val else 'false'}"]
    if isinstance(val, (int, float)):
        return [f"{pad}{key}: {val}"]
    escaped = str(val).replace('"', '\\"')
    return [f'{pad}{key}: "{escaped}"']


def save_config(cfg: NinaConfig, path: Path | None = None) -> None:
    ensure_nina_home()
    cfg_path = path or get_config_path()
    mode = normalize_approval_mode(getattr(cfg, "approval_mode", "auto"))
    lines = [
        "# Nina configuration (secrets belong in ~/.nina/.env)",
        "model:",
        f'  provider: "{cfg.provider}"',
        f'  default: "{cfg.model}"',
        f'  base_url: "{cfg.base_url}"',
        "org:",
        f"  default_budget: {cfg.org_default_budget}",
        "sync:",
        f'  server_url: "{cfg.server_url}"',
        f'  update_source: "{cfg.update_source}"',
        f'workdir: "{cfg.workdir}"',
        f'theme: "{cfg.theme}"',
        f'approval_mode: "{mode}"',
        f"evi_threshold: {cfg.evi_threshold}",
        f"max_steps: {cfg.max_steps}",
    ]
    extra = cfg.extra if isinstance(cfg.extra, dict) else {}
    canonical_keys = {
        "model",
        "provider",
        "base_url",
        "org",
        "sync",
        "server_url",
        "update_source",
        "workdir",
        "theme",
        "approval_mode",
        "evi_threshold",
        "max_steps",
    }
    for key, val in extra.items():
        if key in canonical_keys or val is None:
            continue
        if isinstance(val, dict) and not val:
            continue
        lines.extend(_dump_yaml_block(str(key), val, 0))
    cfg_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _valid_secret(val: str | None) -> str | None:
    cleaned = (val or "").strip()
    if cleaned and not cleaned.startswith("MY_"):
        return cleaned
    return None


# Provider environment keys whose values should never be printed verbatim.
SECRET_ENV_KEYS: frozenset[str] = frozenset(
    {
        "NVIDIA_API_KEY",
        "NIM_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_API_KEY_2",
        "OPENROUTER_API_KEY",
        "OPENAI_API_KEY",
        "LITELLM_API_KEY",
        "ANTHROPIC_API_KEY",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_WEBHOOK_SECRET",
        "VIBER_AUTH_TOKEN",
        "TWILIO_ACCOUNT_SID",
        "TWILIO_AUTH_TOKEN",
        "TWILIO_FROM_NUMBER",
        "SLACK_BOT_TOKEN",
        "SLACK_SIGNING_SECRET",
        "DISCORD_BOT_TOKEN",
        "DISCORD_WEBHOOK_URL",
        "NINA_WEBHOOK_SECRET",
        "NINA_POSTGRES_URL",
        "GITHUB_TOKEN",
    }
)


def redact_secret(value: str | None, *, show: int = 4) -> str:
    """Return a masked representation of a secret for safe display/logging."""
    if not value:
        return "<unset>"
    if len(value) <= show:
        return "*" * len(value)
    return f"{value[:show]}{'*' * (len(value) - show)}"


def mask_secrets(text: str) -> str:
    """Redact any known secret value found inside text (best-effort)."""
    import re

    for env_name in SECRET_ENV_KEYS:
        val = os.environ.get(env_name)
        if val and val in text:
            text = text.replace(val, redact_secret(val))
    return text


def core_home(explicit: str | Path | None = None) -> Path:
    """Resolve a home directory for the core CLI: explicit flag > NINA_HOME > ~/.nina."""
    if explicit not in (None, ""):
        return Path(explicit).expanduser()
    return get_nina_home()


def load_core_env(home: Path) -> None:
    """Load core env layers: <home>/.env, plus workspace .env files for the default home."""
    resolved = Path(home).expanduser().resolve()
    load_env_file(resolved / ".env", populate_os=True)
    if resolved != get_nina_home().resolve():
        return
    cwd = Path.cwd().resolve()
    for candidate in (cwd / ".env", cwd.parent / ".env"):
        if candidate.exists() and candidate.is_file():
            load_env_file(candidate, populate_os=True)


def core_runtime_settings(home: Path) -> dict[str, Any]:
    """Resolve provider, config default model, base URL and key env names for the core CLI.

    Mirrors legacy config semantics without touching the real ~/.nina when --home points elsewhere.
    """
    home = Path(home).expanduser()
    load_core_env(home)
    cfg_path = home / "config.yaml"
    data: dict[str, Any] = {}
    if cfg_path.exists() and cfg_path.is_file():
        try:
            parsed = _parse_simple_yaml(cfg_path.read_text(encoding="utf-8"))
            data = parsed if isinstance(parsed, dict) else {}
        except Exception:
            data = {}
    model_block = data.get("model") if isinstance(data.get("model"), dict) else {}
    provider = str(model_block.get("provider", data.get("provider", "")) or "").strip()
    cfg_model = str(model_block.get("default", data.get("model", "")) or "").strip()
    cfg_base = str(model_block.get("base_url", data.get("base_url", "")) or "").strip()
    if not provider:
        for cand in ("nim", "gemini", "openrouter"):
            meta = PROVIDER_DEFAULTS.get(cand, {})
            names = [str(meta.get("env_key", "")), *(str(k) for k in meta.get("alt_env_keys", ()))]
            if any(os.environ.get(n, "").strip() for n in names if n):
                provider = cand
                break
        provider = provider or "nim"
    meta = PROVIDER_DEFAULTS.get(provider, PROVIDER_DEFAULTS["openai_compatible"])
    base_url = os.environ.get("NINA_BASE_URL", "").strip() or cfg_base or str(meta.get("base_url") or "")
    clean_model = "" if cfg_model.lower() in {"", "auto", "none"} else cfg_model
    return {
        "provider": provider,
        "model": clean_model,
        "theme": str(data.get("theme", os.environ.get("NINA_THEME", "night"))),
        "base_url": base_url,
        "key_env": str(meta.get("env_key") or "OPENAI_API_KEY"),
        "alt_envs": tuple(str(k) for k in meta.get("alt_env_keys", ())),
    }


def get_api_key_for_provider(provider: str) -> str | None:
    load_env_layers()
    meta = PROVIDER_DEFAULTS.get(provider, PROVIDER_DEFAULTS["openai_compatible"])
    candidates = [str(meta["env_key"]), *(str(k) for k in meta.get("alt_env_keys", ()))]

    # 1. Explicit process environment variables (not populated from .env files)
    for env_name in candidates:
        raw = os.environ.get(env_name)
        if raw and _FILE_POPULATED.get(env_name) != raw:
            valid = _valid_secret(raw)
            if valid:
                return valid

    # 2. ~/.nina/.env
    home_env = load_env_file(get_env_path(), populate_os=False)
    for env_name in candidates:
        valid = _valid_secret(home_env.get(env_name))
        if valid:
            return valid

    # 3. Workspace .env fallback
    cwd = Path.cwd().resolve()
    for p in (cwd / ".env", cwd.parent / ".env"):
        local_env = load_env_file(p, populate_os=False)
        for env_name in candidates:
            valid = _valid_secret(local_env.get(env_name))
            if valid:
                return valid
    return None


def read_mcp_servers(home: Path) -> list[dict[str, Any]]:
    """Read only explicitly configured MCP servers; never discover or install commands."""
    from .agent.mcp import validate_servers
    from .presets import MCP_PRESETS

    path = Path(home) / "config.yaml"
    data = _parse_simple_yaml(path.read_text(encoding="utf-8")) if path.is_file() else {}
    raw = data.get("mcp_servers", [])
    if isinstance(raw, dict):
        normalized: list[dict[str, Any]] = []
        allowed_keys = {"command", "args", "env_names", "enabled", "allow_tools"}
        for key, spec in raw.items():
            if not isinstance(spec, dict) or not spec.get("command"):
                continue
            entry: dict[str, Any] = {"name": str(key)}
            for field in allowed_keys:
                if field in spec:
                    entry[field] = spec[field]
            if "env_names" not in entry:
                hint = str(spec.get("env_hint") or (MCP_PRESETS.get(str(key), {}).get("env_hint") or "")).strip()
                if hint:
                    entry["env_names"] = [hint]
            normalized.append(entry)
        raw = normalized
    return validate_servers(raw)
