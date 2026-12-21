"""Offline tests for the Gemini planner adapter. No network calls."""

import pytest

from safedesk.agent import make_llm, run_agent
from safedesk.llm import GeminiLLM, LLMError, _to_contents

from conftest import SHEET_ID, VENDOR_CSV


def test_make_llm_selects_gemini_from_policy(cfg, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    assert cfg.provider == "gemini"
    llm = make_llm(cfg, mock=False)
    assert isinstance(llm, GeminiLLM)
    assert llm.model == cfg.model
    assert llm.max_tokens == cfg.max_tokens


def test_gemini_missing_key_raises_clear_error(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(LLMError, match="GEMINI_API_KEY"):
        GeminiLLM()


def test_gemini_agent_loop_echoes_thought_signature_and_call_id(make_ctx, mock_google, cfg):
    calls = []

    def fake_post(url, headers, payload):
        calls.append({"url": url, "headers": headers, "payload": payload})
        if len(calls) == 1:
            return {"candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [
                {"functionCall": {"name": "read_sheet", "args": {"spreadsheet_id": SHEET_ID}, "id": "fc-1"},
                 "thoughtSignature": "sig-abc"}]}}]}
        return {"candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [
            {"text": "Done reading."}]}}]}

    llm = GeminiLLM(model=cfg.model, max_tokens=cfg.max_tokens, api_key="test-key", post=fake_post)
    ctx = make_ctx(sheet_csv=VENDOR_CSV)
    final = run_agent("Read the vendor sheet.", ctx, llm=llm)

    assert final == "Done reading."
    assert len(calls) == 2

    first = calls[0]
    assert first["url"].endswith(f"/models/{cfg.model}:generateContent")
    assert first["headers"]["x-goog-api-key"] == "test-key"
    decls = first["payload"]["tools"][0]["functionDeclarations"]
    assert {d["name"] for d in decls} >= {"read_sheet", "draft_email", "send_email"}
    assert all("additionalProperties" not in d["parameters"] for d in decls)
    system = first["payload"]["systemInstruction"]["parts"][0]["text"]
    assert system.startswith("You are SafeDesk")
    assert SHEET_ID in system
    assert "northwind-supply.com" in system
    assert "Current local date and time:" in system

    contents = calls[1]["payload"]["contents"]
    assert contents[0] == {"role": "user", "parts": [{"text": "Read the vendor sheet."}]}
    assert contents[1] == {"role": "model", "parts": [
        {"functionCall": {"name": "read_sheet", "args": {"spreadsheet_id": SHEET_ID}, "id": "fc-1"},
         "thoughtSignature": "sig-abc"}]}
    fr = contents[2]["parts"][0]["functionResponse"]
    assert fr["name"] == "read_sheet"
    assert fr["id"] == "fc-1"
    assert "Vendor" in fr["response"]["result"]
    assert ctx.tainted is True


def test_gemini_thought_parts_are_hidden_but_preserved():
    def fake_post(url, headers, payload):
        return {"candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [
            {"text": "private reasoning", "thought": True, "thoughtSignature": "s1"},
            {"text": "All done.", "thoughtSignature": "s2"}]}}]}

    llm = GeminiLLM(api_key="test-key", post=fake_post)
    blocks = llm.create("system", [], [{"role": "user", "content": "hi"}])

    assert [b["type"] for b in blocks] == ["thought", "text"]
    assert blocks[1]["text"] == "All done."

    contents = _to_contents([{"role": "user", "content": "hi"}, {"role": "assistant", "content": blocks}])
    assert contents[1]["parts"][0]["thoughtSignature"] == "s1"
    assert contents[1]["parts"][1] == {"text": "All done.", "thoughtSignature": "s2"}


def test_gemini_function_call_without_id_gets_local_id():
    def fake_post(url, headers, payload):
        return {"candidates": [{"content": {"role": "model", "parts": [
            {"functionCall": {"name": "read_sheet", "args": {"spreadsheet_id": SHEET_ID}}}]}}]}

    llm = GeminiLLM(api_key="test-key", post=fake_post)
    blocks = llm.create("system", [], [{"role": "user", "content": "read"}])
    call = blocks[0]
    assert call["type"] == "tool_use" and call["name"] == "read_sheet"
    assert call["id"].startswith("gemini_call_")
    assert call["_gemini_id"] is None

    contents = _to_contents([
        {"role": "user", "content": "read"},
        {"role": "assistant", "content": blocks},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": call["id"], "content": "rows"}]},
    ])
    fr = contents[2]["parts"][0]["functionResponse"]
    assert fr == {"name": "read_sheet", "response": {"result": "rows"}}
    assert "id" not in fr


def test_gemini_model_prefix_is_stripped():
    urls = []

    def fake_post(url, headers, payload):
        urls.append(url)
        return {"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]}}]}

    llm = GeminiLLM(model="models/gemini-4-hydrogen", api_key="test-key", post=fake_post)
    llm.create("system", [], [{"role": "user", "content": "hi"}])
    assert llm.model == "gemini-4-hydrogen"
    assert urls[0].endswith("/models/gemini-4-hydrogen:generateContent")


def test_gemini_empty_candidates_raises():
    llm = GeminiLLM(api_key="test-key", post=lambda url, headers, payload: {"promptFeedback": {"blockReason": "SAFETY"}})
    with pytest.raises(LLMError, match="no candidates"):
        llm.create("system", [], [{"role": "user", "content": "hi"}])
