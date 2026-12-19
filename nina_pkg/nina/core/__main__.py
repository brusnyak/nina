"""python3 -m nina.core entrypoint (delegates to nina.agent.runner)."""
from __future__ import annotations

import sys

from ..agent.runner import build, help_text, main, read_message, resolve_model  # noqa: F401
from .llm import llm_from_env  # noqa: F401

if __name__ == "__main__":
    sys.exit(main())
