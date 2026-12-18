from __future__ import annotations

import json
import sys
from typing import Callable

from .types import Event


def make_sink(as_json: bool) -> Callable[[Event], None]:
    def sink(e: Event) -> None:
        if as_json:
            print(json.dumps({"kind": e.kind, **{k: v for k, v in e.data.items() if k != "result"}}, default=str), flush=True)
        elif e.kind == "tool_start":
            arg = next(iter(e.data.get("args", {}).values()), "")
            print(f"  · {e.data['name']} {str(arg)[:70]}", file=sys.stderr, flush=True)
        elif e.kind == "tool_end" and not e.data.get("ok"):
            print(f"    ✗ {str(e.data.get('result', {}).get('error', ''))[:100]}", file=sys.stderr, flush=True)
    return sink
