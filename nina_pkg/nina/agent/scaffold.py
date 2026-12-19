"""scaffold_agent: create a new standalone agent project on top of Nina's core loop, then prove the skeleton is green."""
from __future__ import annotations

import re
import string
import subprocess
import sys
from pathlib import Path
from typing import Any

from ..core.types import Tool, ToolCtx

TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "agent"
NAME = re.compile(r"^[a-z][a-z0-9_-]{1,40}$")
PKG = Path(__file__).resolve().parents[2]


def scaffold(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    name, purpose = str(a.get("name", "")), " ".join(str(a.get("purpose", "")).split())
    if not NAME.match(name):
        return {"ok": False, "error": "name must be lowercase letters, digits, - or _ (2-41 chars)"}
    if not purpose or len(purpose) > 400:
        return {"ok": False, "error": "purpose is required (one or two sentences, max 400 chars)"}
    root = ctx.workdir.resolve()
    dest = (root / name).resolve()
    try:
        dest.relative_to(root)
    except ValueError:
        return {"ok": False, "error": "destination must stay inside the working directory"}
    if dest.exists():
        return {"ok": False, "error": f"{name} already exists; choose another name or edit it directly"}
    values = {"name": name, "purpose": purpose, "nina_pkg": str(PKG)}
    made = []
    for src in sorted(TEMPLATE.rglob("*.tmpl")):
        out = dest / src.relative_to(TEMPLATE).with_suffix("")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(string.Template(src.read_text(encoding="utf-8")).substitute(values), encoding="utf-8")
        made.append(str(out.relative_to(root)))
    proc = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"], cwd=dest, capture_output=True, text=True, timeout=120,
                          env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(Path.home()), "PYTHONDONTWRITEBYTECODE": "1"})
    ok = proc.returncode == 0
    return {"ok": ok, "path": str(dest.relative_to(root)), "files": made, "skeleton_tests_pass": ok,
            "next": "Fill SPEC.md, add tools in my_tools() with a failing test first, edit SYSTEM.md, then do one real run.",
            **({} if ok else {"test_output": (proc.stderr or proc.stdout)[-600:]})}


def scaffold_tool() -> Tool:
    return Tool("scaffold_agent",
                "Create a new agent project (a bot or automation with its own tools, tests and spec) on top of Nina's core loop, inside the working directory, "
                "and run its skeleton tests. Then edit SPEC.md, my_tools() and SYSTEM.md for the real job.",
                {"type": "object", "properties": {"name": {"type": "string"}, "purpose": {"type": "string"}}, "required": ["name", "purpose"]},
                scaffold, "write", ("agent", "bot", "scaffold", "new", "create", "template", "automation"))
