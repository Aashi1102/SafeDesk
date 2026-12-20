"""LLM clients. The planner LLM only proposes calls; it has no write credentials."""

from __future__ import annotations

import os
from typing import Any

from .schemas import TOOL_SCHEMAS


class LLMError(RuntimeError):
    pass


class AnthropicLLM:
    """Anthropic Messages API with tool use (the real planner)."""

    def __init__(self, model: str = "claude-sonnet-5-5", max_tokens: int = 2048, api_key: str | None = None):
        key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise LLMError("ANTHROPIC_API_KEY is not set. Use --mock, or put the key in .env.")
        try:
            import anthropic
        except ImportError as e:  # pragma: no cover
            raise LLMError("anthropic package is not installed. Run: pip install -e .") from e
        self.client = anthropic.Anthropic(api_key=key)
        self.model = model
        self.max_tokens = max_tokens

    def create(self, system: str, tools: list[dict], messages: list[dict]) -> list[dict]:
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            tools=tools or TOOL_SCHEMAS,
            messages=messages,
        )
        blocks: list[dict] = []
        for b in resp.content:
            btype = getattr(b, "type", None)
            if btype == "text":
                blocks.append({"type": "text", "text": b.text})
            elif btype == "tool_use":
                blocks.append({"type": "tool_use", "id": b.id, "name": b.name, "input": dict(b.input or {})})
        return blocks
