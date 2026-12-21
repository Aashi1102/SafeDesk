"""LLM clients. The planner LLM only proposes calls; it has no write credentials.

Supported providers:
  anthropic - Anthropic Messages API with tool use (default)
  gemini    - Google Gemini API (generateContent) with function calling.
              A free API key is available at https://aistudio.google.com/apikey
"""

from __future__ import annotations

import copy
import os
import time
import uuid
from typing import Any, Callable
from urllib.parse import quote

from .schemas import TOOL_SCHEMAS

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"


class LLMError(RuntimeError):
    pass


def api_key_env(provider: str) -> str:
    """Name of the environment variable that holds the API key for a provider."""
    return "GEMINI_API_KEY" if provider == "gemini" else "ANTHROPIC_API_KEY"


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


def _clean_schema(node: Any) -> Any:
    """Remove JSON Schema keys that Gemini's OpenAPI subset does not accept."""
    if isinstance(node, dict):
        return {k: _clean_schema(v) for k, v in node.items()
                if k not in ("additionalProperties", "$schema")}
    if isinstance(node, list):
        return [_clean_schema(v) for v in node]
    return node


def _gemini_tools(tools: list[dict]) -> list[dict]:
    decls = []
    for t in tools or []:
        params = _clean_schema(copy.deepcopy(t.get("input_schema") or {"type": "object", "properties": {}}))
        decls.append({
            "name": t["name"],
            "description": t.get("description", ""),
            "parameters": params,
        })
    return [{"functionDeclarations": decls}] if decls else []


def _to_contents(messages: list[dict]) -> list[dict]:
    """Convert the agent's Anthropic-style messages into Gemini `contents`.

    Raw Gemini parts (including `thoughtSignature` and functionCall `id`) are echoed
    back exactly as received. Gemini 3 rejects a function call round-trip without it.
    """
    calls: dict[str, dict[str, Any]] = {}
    for m in messages:
        if m.get("role") == "assistant" and isinstance(m.get("content"), list):
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    calls[str(b.get("id", ""))] = {
                        "name": str(b.get("name", "")),
                        "gemini_id": b.get("_gemini_id"),
                    }

    contents: list[dict] = []
    for m in messages:
        role = m.get("role")
        content = m.get("content")
        if role == "user" and isinstance(content, str):
            contents.append({"role": "user", "parts": [{"text": content}]})
        elif role == "assistant" and isinstance(content, list):
            parts: list[dict] = []
            for b in content:
                if not isinstance(b, dict):
                    continue
                raw = b.get("_gemini_part")
                if isinstance(raw, dict):
                    parts.append(copy.deepcopy(raw))
                elif b.get("type") == "text" and b.get("text"):
                    parts.append({"text": str(b["text"])})
                elif b.get("type") == "tool_use":
                    fc: dict[str, Any] = {"name": str(b.get("name", "")), "args": dict(b.get("input") or {})}
                    if b.get("_gemini_id"):
                        fc["id"] = b["_gemini_id"]
                    parts.append({"functionCall": fc})
            if parts:
                contents.append({"role": "model", "parts": parts})
        elif role == "user" and isinstance(content, list):
            parts = []
            for b in content:
                if not isinstance(b, dict) or b.get("type") != "tool_result":
                    continue
                tid = str(b.get("tool_use_id", ""))
                meta = calls.get(tid, {})
                fr: dict[str, Any] = {
                    "name": meta.get("name", ""),
                    "response": {"result": str(b.get("content", ""))},
                }
                if meta.get("gemini_id"):
                    fr["id"] = meta["gemini_id"]
                parts.append({"functionResponse": fr})
            if parts:
                contents.append({"role": "user", "parts": parts})
    return contents


class GeminiLLM:
    """Google Gemini API planner (generateContent with function calling)."""

    def __init__(self, model: str = "gemini-helium", max_tokens: int = 2048,
                 api_key: str | None = None, post: Callable[[str, dict, dict], Any] | None = None):
        key = api_key or os.environ.get("GEMINI_API_KEY")
        if not key:
            raise LLMError("GEMINI_API_KEY is not set. Get a free key at "
                           "https://aistudio.google.com/apikey and put it in .env. Or use --mock.")
        model = str(model).strip()
        if model.startswith("models/"):
            model = model[len("models/"):]
        self.model = model
        self.max_tokens = max_tokens
        self.api_key = key
        self._post = post or self._default_post

    def _default_post(self, url: str, headers: dict, payload: dict) -> dict:
        try:
            import httpx
        except ImportError as e:  # pragma: no cover
            raise LLMError("httpx package is not installed. Run: pip install -e .") from e
        r = None
        for attempt in range(3):
            try:
                r = httpx.post(url, headers=headers, json=payload, timeout=120.0)
            except httpx.HTTPError as e:
                raise LLMError(f"Gemini request failed: {type(e).__name__}: {e}") from e
            # 429 / 503 are transient (rate limit, "high demand"). Wait and retry.
            if r.status_code in (429, 500, 503, 504) and attempt < 2:
                time.sleep(3 * (attempt + 1))
                continue
            break
        if r.status_code >= 400:
            try:
                msg = r.json().get("error", {}).get("message", r.text)
            except Exception:
                msg = r.text
            raise LLMError(f"Gemini API error {r.status_code}: {str(msg)[:400]}")
        try:
            return r.json()
        except Exception as e:
            raise LLMError(f"Gemini returned invalid JSON: {e}") from e

    def create(self, system: str, tools: list[dict], messages: list[dict]) -> list[dict]:
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": _to_contents(messages),
            "generationConfig": {"maxOutputTokens": int(self.max_tokens)},
        }
        tool_defs = _gemini_tools(tools or TOOL_SCHEMAS)
        if tool_defs:
            payload["tools"] = tool_defs

        url = f"{GEMINI_BASE_URL}/{quote(self.model, safe='-._')}:generateContent"
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        data = self._post(url, headers, payload)
        if not isinstance(data, dict):
            raise LLMError("Gemini returned an unexpected response.")

        candidates = data.get("candidates") or []
        if not candidates:
            feedback = data.get("promptFeedback") or data.get("error") or {}
            raise LLMError(f"Gemini returned no candidates: {str(feedback)[:300]}")
        cand = candidates[0] or {}
        parts = ((cand.get("content") or {}).get("parts")) or []

        blocks: list[dict] = []
        for part in parts:
            if not isinstance(part, dict):
                continue
            if "functionCall" in part:
                fc = part.get("functionCall") or {}
                gid = fc.get("id")
                blocks.append({
                    "type": "tool_use",
                    "id": str(gid or f"gemini_call_{uuid.uuid4().hex[:12]}"),
                    "name": str(fc.get("name", "")),
                    "input": dict(fc.get("args") or {}),
                    "_gemini_part": copy.deepcopy(part),
                    "_gemini_id": gid,
                })
            elif part.get("thought") is True:
                # Keep thinking parts for the next request, but never show them as the answer.
                blocks.append({"type": "thought", "_gemini_part": copy.deepcopy(part)})
            elif "text" in part:
                blocks.append({
                    "type": "text",
                    "text": str(part.get("text") or ""),
                    "_gemini_part": copy.deepcopy(part),
                })

        if not blocks:
            reason = cand.get("finishReason", "unknown")
            raise LLMError(f"Gemini returned an empty response (finishReason={reason}). "
                           "Try raising max_tokens in config/policy.yaml.")
        return blocks
