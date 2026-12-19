"""Keylog recording: JSONL records of key names/indexes only.

This module deliberately never handles secret values. Records only carry
key names, indexes, counts, model names, and token counts.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

_KEY_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")

_FIELDS = ("ts", "key_name", "key_index", "key_count", "model", "tokens")


def record_line(ts, key_name, key_index, key_count, model, tokens) -> str:
    """Return a JSON string with exactly the six keylog fields.

    Raises ValueError if key_name does not match ^[A-Z][A-Z0-9_]*$.
    """
    if not isinstance(key_name, str) or not _KEY_NAME.match(key_name):
        raise ValueError(f"invalid key_name: {key_name!r}")
    record = {
        "ts": ts,
        "key_name": key_name,
        "key_index": key_index,
        "key_count": key_count,
        "model": model,
        "tokens": tokens,
    }
    return json.dumps(record, separators=(",", ":"))


def append_record(path, **kw) -> bool:
    """Append record_line(...) plus newline to path.

    Creates parent directories. Returns True on success, False on OSError
    (never raises).
    """
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        line = record_line(**kw)
        with p.open("a", encoding="utf-8") as f:
            f.write(line)
            f.write("\n")
        return True
    except OSError:
        return False


def summarize(path) -> dict:
    """Map key_name to call count from a JSONL log file.

    Missing file returns {}.
    """
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError:
        return {}
    counts: dict[str, int] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        name = rec.get("key_name")
        if isinstance(name, str):
            counts[name] = counts.get(name, 0) + 1
    return counts
