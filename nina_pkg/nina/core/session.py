from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any


class Session:
    """Append-only JSONL conversation log. A torn last line (crash mid-write) is skipped, not fatal."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, msg: dict[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(msg, ensure_ascii=False) + "\n")

    @property
    def events_path(self) -> Path:
        """Harness events live beside, not inside, the transcript: the transcript is replayed to the model."""
        return self.path.parent / "events" / self.path.name

    def log_event(self, kind: str, **data: Any) -> bool:
        """Append one harness event (verify, repair_round, turn_end). Never raises: an observer log must not break a turn."""
        try:
            self.events_path.parent.mkdir(parents=True, exist_ok=True)
            with self.events_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": time.time(), "event": kind, **data}, ensure_ascii=False, default=str) + "\n")
            return True
        except OSError as exc:
            if not getattr(self, "_event_warned", False):
                self._event_warned = True
                print(f"nina: event log unavailable: {exc}", file=sys.stderr)
            return False

    def messages(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out: list[dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def replace(self, msgs: list[dict[str, Any]]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in msgs), encoding="utf-8")
        tmp.replace(self.path)

    def repair_interrupted(self) -> int:
        """After Ctrl+C or a crash mid-batch: give every dangling tool call a stub result so the history stays valid for the API.
        Returns how many stubs were added; calling it again adds none."""
        msgs = self.messages()
        answered = {m.get("tool_call_id") for m in msgs if m.get("role") == "tool"}
        added = 0
        for m in msgs:
            for c in (m.get("tool_calls") or []) if m.get("role") == "assistant" else []:
                if c.get("id") not in answered:
                    self.append({"role": "tool", "tool_call_id": c["id"], "content": '{"ok": false, "error": "interrupted by the user"}'})
                    answered.add(c.get("id"))
                    added += 1
        return added
