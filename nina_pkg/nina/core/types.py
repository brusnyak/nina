from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class Event:
    """Everything the loop reports. Sinks (CLI, Telegram, voice, daemon) subscribe to these."""

    kind: str  # text_delta | tool_start | tool_end | turn_end | status
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolCtx:
    workdir: Path
    loaded: set[str]  # non-core tool names made callable by tool_search
    emit: Callable[[Event], None]


@dataclass
class Tool:
    name: str
    description: str
    schema: dict[str, Any]  # JSON schema of the arguments
    run: Callable[[ToolCtx, dict[str, Any]], dict[str, Any]]
    risk: str = "read"  # read | write | exec
    tags: tuple[str, ...] = ()
