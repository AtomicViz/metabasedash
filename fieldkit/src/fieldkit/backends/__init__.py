from __future__ import annotations

import os

from .base import SYSTEM_PROMPT, Backend, ToolRequest, Turn
from .offline import OfflineBackend

__all__ = ["SYSTEM_PROMPT", "Backend", "ToolRequest", "Turn", "OfflineBackend", "make_backend"]


def make_backend(kind: str = "auto", model: str | None = None, effort: str | None = None) -> Backend:
    """'auto' picks Claude when ANTHROPIC_API_KEY is set, else the offline backend."""
    if kind == "auto":
        kind = "claude" if os.environ.get("ANTHROPIC_API_KEY") else "offline"
    if kind == "offline":
        return OfflineBackend()
    if kind == "claude":
        from .claude import ClaudeBackend

        return ClaudeBackend(model=model, effort=effort)
    raise ValueError(f"unknown backend {kind!r} (use auto, offline or claude)")
