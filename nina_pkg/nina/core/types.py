from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class Event:
    kind: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolCtx:
    workdir: Path
    loaded: set[str]
    emit: Callable[[Event], None]


@dataclass
class Tool:
    name: str
    description: str
    schema: dict[str, Any]
    run: Callable[[ToolCtx, dict[str, Any]], dict[str, Any]]
    risk: str = "read"
    tags: tuple[str, ...] = ()
