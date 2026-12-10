"""Real Anthropic SDK, fake network.

The genuine ``anthropic.Anthropic().messages.create`` code path (request building, JSON parsing into SDK
types, retries) runs against an in-process HTTP transport that plays back canned API responses. This
verifies OUR use of the SDK and tool-use protocol. It is NOT a live API test: no Claude model ever
produced these responses.
"""
from __future__ import annotations

import json

import anthropic
import httpx2 as httpx
import pytest

from agent.conversation import ConversationManager
from agent.llm_client import AnthropicLLM, LLMError
from agent.tools import TOOLS
from tests.agent_helpers import NOW, count, to_confirmation
from tests.conftest import RETAILER

_n = iter(range(1, 10_000))


def api_message(content, stop_reason):
    return {"id": f"msg_{next(_n)}", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": content, "stop_reason": stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5}}


def text_msg(t):
    return api_message([{"type": "text", "text": t}], "end_turn")


def tool_msg(*calls, thinking=True):
    content = [{"type": "thinking", "thinking": "plan", "signature": "sig-abc"}] if thinking else []
    content += [{"type": "tool_use", "id": cid, "name": name, "input": args} for cid, name, args in calls]
    return api_message(content, "tool_use")


class FakeAnthropic:
    """Queue of HTTP responses (dict -> 200 JSON, int -> that status). Records every request body."""

    def __init__(self, *responses):
        self.queue, self.bodies, self.headers = list(responses), [], []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.bodies.append(json.loads(request.content))
        self.headers.append(dict(request.headers))
        item = self.queue.pop(0)
        if isinstance(item, int):
            return httpx.Response(item, json={"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}})
        return httpx.Response(200, json=item)

    def llm(self, **kw) -> AnthropicLLM:
        client = anthropic.Anthropic(api_key="test-key-not-real", max_retries=kw.pop("max_retries", 1),
                                     http_client=httpx.Client(transport=httpx.MockTransport(self.handler)))
        return AnthropicLLM(client=client, **kw)


def history_is_valid(messages) -> None:
    """Strict alternation; every tool_use is answered by exactly one tool_result (same id) in the very next user message."""
    roles = [m["role"] for m in messages]
    assert all(a != b for a, b in zip(roles, roles[1:])), roles
    for i, m in enumerate(messages):
        if m["role"] != "assistant" or not isinstance(m["content"], list):
            continue
        ids = [b["id"] for b in m["content"] if b.get("type") == "tool_use"]
        if not ids:
            continue
        assert i + 1 < len(messages), f"unanswered tool_use {ids}"
        results = [b["tool_use_id"] for b in messages[i + 1]["content"] if b.get("type") == "tool_result"]
        assert results == ids, (ids, results)
        assert messages[i + 1]["content"][0]["type"] == "tool_result"          # results first in the user turn


def mgr_for(engine, fake, **kw):
    return ConversationManager(engine, fake.llm(**kw), clock=lambda: NOW)


def test_request_shape_matches_messages_create_contract(engine):
    fake = FakeAnthropic(text_msg("Namaste ji!"))
    start = mgr_for(engine, fake, model="claude-opus-5-5").start_conversation(RETAILER)
    body, hdr = fake.bodies[0], fake.headers[0]
    assert start["ok"] and start["reply"] == "Namaste ji!"
    assert body["model"] == "claude-opus-5-5" and body["max_tokens"] > 0
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"} and "cache_control" not in body["system"][1]
    assert [t["name"] for t in body["tools"]] == list(TOOLS)                       # exactly the approved tools
    assert all(t["input_schema"]["type"] == "object" for t in body["tools"])
    assert "thinking" not in body and "tool_choice" not in body                    # Opus 5.5: thinking always on; auto tool choice
    assert body["messages"][0]["role"] == "user"
    assert "test-key-not-real" in " ".join(hdr.values())                           # sent as an auth header (SDK decides which)
    assert "test-key-not-real" not in json.dumps(body)                              # never in the request body
    assert "anthropic-version" in hdr


def test_tool_use_roundtrip_with_thinking_blocks_and_ids(engine):
    fake = FakeAnthropic(text_msg("Namaste ji, aap kaun?"),
                         tool_msg(("toolu_A1", "verify_identity", {"stated_name": "Modern Kirana Store"})),
                         text_msg("Dhanyavaad ji."))
    mgr = mgr_for(engine, fake)
    sid = mgr.start_conversation(RETAILER)["session_id"]
    r = mgr.process_retailer_message(sid, "Main Modern Kirana Store se bol raha hoon")
    assert r.reply == "Dhanyavaad ji." and r.state == "PERMISSION"
    second = fake.bodies[-1]["messages"]                                            # request after the tool turn
    assistant, tool_turn = second[-2], second[-1]
    assert [b["type"] for b in assistant["content"]] == ["thinking", "tool_use"]
    assert assistant["content"][0] == {"type": "thinking", "thinking": "plan", "signature": "sig-abc"}   # replayed unchanged
    assert tool_turn["role"] == "user" and tool_turn["content"][0]["type"] == "tool_result"
    assert tool_turn["content"][0]["tool_use_id"] == "toolu_A1"
    assert json.loads(tool_turn["content"][0]["content"])["code"] == "IDENTITY_VERIFIED"
    history_is_valid(mgr.get_session(sid).messages)


def test_multiple_tool_calls_in_one_response(engine):
    fake = FakeAnthropic(text_msg("Namaste"), tool_msg(("t1", "verify_identity", {"stated_name": "Modern Kirana Store"})), text_msg("Ji."),
                         tool_msg(("t2", "report_retailer_intent", {"intent": "PROCEED"})), text_msg("Bataiye."),
                         tool_msg(("t3", "recommend", {}), ("t4", "search_products", {"query": "Parachute 500 ml"}),
                                  ("t5", "no_such_tool", {})), text_msg("Parachute 500 ml?"))
    mgr = mgr_for(engine, fake)
    sid = mgr.start_conversation(RETAILER)["session_id"]
    for line in ("Modern Kirana Store bol raha hoon", "haan bataiye", "mujhe Parachute chahiye"):
        mgr.process_retailer_message(sid, line)
    results = fake.bodies[-1]["messages"][-1]["content"]
    assert [b["tool_use_id"] for b in results] == ["t3", "t4", "t5"]                # same order, one user message
    assert [json.loads(b["content"])["code"] for b in results] == ["RECOMMENDATIONS", "MATCH", "UNKNOWN_TOOL"]
    assert results[2]["is_error"] is True and "is_error" not in results[0]         # errors flagged, others not
    history_is_valid(mgr.get_session(sid).messages)


def test_no_tool_result_lost_across_turns(engine):
    fake = FakeAnthropic(text_msg("Namaste"), tool_msg(("t1", "verify_identity", {"stated_name": "Modern Kirana Store"})), text_msg("Ji."),
                         text_msg("Theek hai ji."))
    mgr = mgr_for(engine, fake)
    sid = mgr.start_conversation(RETAILER)["session_id"]
    mgr.process_retailer_message(sid, "Modern Kirana Store bol raha hoon")
    mgr.process_retailer_message(sid, "haan")
    last = fake.bodies[-1]["messages"]
    ids = [b["tool_use_id"] for m in last if isinstance(m["content"], list) for b in m["content"] if b.get("type") == "tool_result"]
    assert ids == ["t1"]                                                            # still present in later turns
    history_is_valid(last)


def test_429_retry_is_safe_and_side_effects_happen_once(engine):
    fake = FakeAnthropic(text_msg("Namaste"), tool_msg(("t1", "verify_identity", {"stated_name": "Modern Kirana Store"})), text_msg("Ji."),
                         tool_msg(("t2", "report_retailer_intent", {"intent": "PROCEED"})), text_msg("Bataiye."),
                         429,                                                       # SDK retries this model call...
                         tool_msg(("t3", "search_products", {"query": "Parachute 500 ml"}),
                                  ("t4", "add_item", {"sku_id": "P001", "quantity_text": "das"})), text_msg("Das add kiye."))
    mgr = mgr_for(engine, fake)
    sid = mgr.start_conversation(RETAILER)["session_id"]
    for line in ("Modern Kirana Store bol raha hoon", "haan bataiye", "Parachute 500 ml das chahiye"):
        mgr.process_retailer_message(sid, line)
    assert len(fake.bodies) == 8                                                    # 7 responses + 1 retried request
    assert count(engine, "cart_items") == 1 and count(engine, "carts") == 1        # ...and nothing ran twice
    assert [t["tool"] for t in mgr.get_session(sid).tool_history].count("add_item") == 1


def test_persistent_429_degrades_without_orders(engine):
    fake = FakeAnthropic(text_msg("Namaste"), 429, 429)
    mgr = mgr_for(engine, fake)
    sid = mgr.start_conversation(RETAILER)["session_id"]
    r = mgr.process_retailer_message(sid, "hello")
    assert r.degraded and r.closed and count(engine, "orders") == 0 and count(engine, "escalations") == 1


@pytest.mark.parametrize("stop", ["max_tokens", "pause_turn", "model_context_window_exceeded"])
def test_unusable_stop_reasons_never_execute_tools(engine, stop):
    truncated = tool_msg(("t1", "verify_identity", {"stated_name": "Modern Kirana Store"}))
    truncated["stop_reason"] = stop
    fake = FakeAnthropic(text_msg("Namaste"), truncated)
    mgr = mgr_for(engine, fake)
    sid = mgr.start_conversation(RETAILER)["session_id"]
    r = mgr.process_retailer_message(sid, "Modern Kirana Store bol raha hoon")
    assert r.degraded and not mgr.get_session(sid).verified and mgr.get_session(sid).tool_history == []


def test_auth_error_is_reported_without_key(engine):
    fake = FakeAnthropic(401)
    with pytest.raises(LLMError) as info:
        fake.llm(max_retries=0).create_message([], [{"role": "user", "content": "hi"}], [])
    assert info.value.kind == "auth" and "test-key-not-real" not in str(info.value)


def test_full_confirmed_order_history_is_valid(engine):
    mgr, llm, sid = to_confirmation(engine)
    from agent.testing import say, use
    llm.reply(use(("confirm_order", {})), use(("end_call", {"outcome": "ORDER_PLACED"})), say("Order ho gaya ji."))
    mgr.process_retailer_message(sid, "Haan confirm kar dijiye")
    history_is_valid(mgr.get_session(sid).messages)


def test_auth_failure_reports_sanitised_status_type_and_message_without_secrets(engine):
    """401 from the (fake) API: LLMError keeps kind=auth and exposes only status, error type, message, request id."""
    from agent.llm_client import LLMError

    def handler(request):
        return httpx.Response(401, headers={"request-id": "req_abc"}, json={"type": "error", "error": {
            "type": "authentication_error", "message": "invalid x-api-key sk-ant-api03-SECRETVALUE123"}})
    client = anthropic.Anthropic(api_key="sk-ant-api03-SECRETVALUE123", max_retries=0,
                                 http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    llm = AnthropicLLM(client=client)
    with pytest.raises(LLMError) as ei:
        llm.create_message([{"type": "text", "text": "s"}], [{"role": "user", "content": "hi"}], [])
    d = ei.value.diagnostic()
    assert d["kind"] == "auth" and d["status"] == 401 and d["error_type"] == "authentication_error"
    assert "SECRETVALUE" not in str(d) and "SECRETVALUE" not in str(ei.value) and "[redacted]" in d["detail"]


# ------------------------------------------------------------------ free / local OpenAI-compatible backend (fake transport)
def _compat(responses, monkeypatch, provider="groq", model="some-model"):
    import json as _json
    from agent.llm_openai_compat import OpenAICompatLLM
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test-not-real")
    seen = []

    def transport(url, headers, body, timeout):
        seen.append((url, headers, _json.loads(body)))
        status, payload = responses.pop(0)
        return status, _json.dumps(payload).encode()
    return OpenAICompatLLM(provider, model, transport=transport, sleep=lambda s: None, max_retries=1), seen


def test_compat_translates_history_tools_and_tool_calls(monkeypatch):
    ok = {"id": "x1", "model": "m", "usage": {"prompt_tokens": 5, "completion_tokens": 2}, "choices": [{
        "finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "get_summary", "arguments": "{}"}}]}}]}
    llm, seen = _compat([(200, ok)], monkeypatch)
    hist = [{"role": "user", "content": "hi"},
            {"role": "assistant", "content": [{"type": "thinking", "thinking": "x"}, {"type": "text", "text": "Namaste"},
                                              {"type": "tool_use", "id": "t0", "name": "verify_identity", "input": {"stated_name": "A"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t0", "content": "{\"ok\": true}"}]}]
    r = llm.create_message([{"type": "text", "text": "SYS", "cache_control": {"type": "ephemeral"}}], hist,
                           [{"name": "get_summary", "description": "d", "input_schema": {"type": "object", "properties": {}}}])
    url, headers, body = seen[0]
    assert url.endswith("/chat/completions") and headers["Authorization"] == "Bearer gsk-test-not-real"
    roles = [m["role"] for m in body["messages"]]
    assert roles == ["system", "user", "assistant", "tool"] and body["messages"][2]["tool_calls"][0]["id"] == "t0"
    assert body["tools"][0]["function"]["name"] == "get_summary"
    assert r.stop_reason == "tool_use" and r.tool_calls[0].name == "get_summary" and r.content[0]["type"] == "tool_use"


def test_compat_errors_are_normalised_and_unsafe_output_is_rejected(monkeypatch):
    from agent.llm_client import LLMError
    bad = {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
        {"id": "c", "function": {"name": "add_item", "arguments": "{not json"}}]}}]}
    cut = {"choices": [{"finish_reason": "length", "message": {"content": "par"}}]}
    for resp, kind in (((401, {"error": {"message": "bad key gsk-secret-1234567890", "type": "invalid_api_key"}}), "auth"),
                       ((429, {}), "rate_limit"), ((503, {}), "server"), ((200, bad), "other"), ((200, cut), "truncated")):
        llm, _ = _compat([resp, resp], monkeypatch)
        with pytest.raises(LLMError) as ei:
            llm.create_message([], [{"role": "user", "content": "x"}], [])
        assert ei.value.kind == kind and "secret" not in str(ei.value.diagnostic())


def test_compat_not_configured_without_key_or_model(monkeypatch):
    from agent.llm_openai_compat import OpenAICompatLLM
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert not OpenAICompatLLM("groq", "m").is_configured()
    assert OpenAICompatLLM("ollama", "llama3.1").is_configured()          # local: no key needed
    assert not OpenAICompatLLM("ollama", "").is_configured()


def test_compat_echoes_provider_extra_content_such_as_gemini_thought_signature(monkeypatch):
    sig = {"google": {"thought_signature": "abc123"}}
    ok = {"choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
        {"id": "c1", "type": "function", "extra_content": sig, "function": {"name": "get_summary", "arguments": "{}"}}]}}]}
    llm, seen = _compat([(200, ok), (200, {"choices": [{"finish_reason": "stop", "message": {"content": "ok"}}]})], monkeypatch)
    r1 = llm.create_message([], [{"role": "user", "content": "hi"}], [])
    assert r1.content[0]["extra_content"] == sig                         # kept in the history block
    hist = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": r1.content},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "{}"}]}]
    llm.create_message([], hist, [])
    assert seen[1][2]["messages"][2]["tool_calls"][0]["extra_content"] == sig   # sent back unchanged
