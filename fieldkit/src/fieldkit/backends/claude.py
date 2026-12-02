"""Claude backend: Anthropic Messages API with client-side tool use.

A manual tool loop (rather than the SDK's beta tool runner) because the agent
loop in ``fieldkit.agent`` owns tool execution, write gating and grounding
checks for every backend. This class only turns tool results into a request
and a response into a ``Turn``.

Request shape (claude-opus-5-5 defaults, configurable):
- adaptive thinking, explicit ``output_config.effort`` (Opus 5.5 defaults to
  ``medium``; we set it explicitly so a model rotation does not silently change it)
- ``tool_choice`` left at auto (forced tool choice is rejected on Opus 5.5)
- ``strict: true`` tool schemas
- server-side refusal fallbacks (``fallbacks="default"``) through the beta
  endpoint; turn off with ``fallbacks=False`` / ``FIELDKIT_FALLBACKS=0``
- the assistant ``response.content`` is appended back unchanged every turn,
  so thinking blocks round-trip as the API requires
"""

from __future__ import annotations

import json
import os
from typing import Any

from ..tools import ToolCall
from .base import ToolRequest, Turn

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT = "medium"
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def to_claude_tools(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"name": s["name"], "description": s["description"], "input_schema": s["input_schema"], "strict": True}
        for s in specs
    ]


class ClaudeBackend:
    name = "claude"

    def __init__(
        self,
        model: str | None = None,
        effort: str | None = None,
        max_tokens: int = 16000,
        fallbacks: bool | None = None,
        client: Any = None,
    ):
        self.model = model or os.environ.get("FIELDKIT_MODEL") or DEFAULT_MODEL
        self.effort = effort or os.environ.get("FIELDKIT_EFFORT") or DEFAULT_EFFORT
        self.max_tokens = max_tokens
        if fallbacks is None:
            fallbacks = os.environ.get("FIELDKIT_FALLBACKS", "1") != "0"
        self.fallbacks = fallbacks
        if client is None:
            import anthropic  # imported lazily so the offline path needs no SDK

            client = anthropic.Anthropic()
        self.client = client
        self.system = ""
        self.tools: list[dict[str, Any]] = []
        self.messages: list[dict[str, Any]] = []
        self.last_response: Any = None

    def start(self, system: str, question: str, tools: list[dict[str, Any]]) -> None:
        self.system = system
        self.tools = to_claude_tools(tools)
        self.messages = [{"role": "user", "content": question}]

    def _request_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": self.system,
            "tools": self.tools,
            "messages": self.messages,
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": self.effort},
        }
        if self.fallbacks:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        return kwargs

    def step(self, results: list[tuple[ToolRequest, ToolCall]] | None) -> Turn:
        if results:
            # All results for one assistant turn go back in a single user message.
            self.messages.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": req.id,
                            "content": json.dumps(call.output),
                            **({"is_error": True} if call.is_error else {}),
                        }
                        for req, call in results
                    ],
                }
            )
        response = self.client.beta.messages.create(**self._request_kwargs())
        self.last_response = response
        # Append the content unchanged (thinking blocks included).
        self.messages.append({"role": "assistant", "content": response.content})

        text = "\n".join(b.text for b in response.content if getattr(b, "type", None) == "text").strip()
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            cat = getattr(details, "category", None) if details else None
            return Turn(text=f"The model declined this request (category: {cat}).", stop_reason="refusal")
        requests = [
            ToolRequest(b.id, b.name, dict(b.input))
            for b in response.content
            if getattr(b, "type", None) == "tool_use"
        ]
        if response.stop_reason == "tool_use" and requests:
            return Turn(text=text, tool_requests=requests, stop_reason="tool_use")
        return Turn(text=text, stop_reason=response.stop_reason or "end_turn")
