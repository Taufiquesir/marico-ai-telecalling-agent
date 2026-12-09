"""Unit tests for the agent building blocks (no network, no paid API)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import anthropic
try:                      # the SDK vendors httpx under this name in newer releases
    import httpx2 as httpx
except ImportError:       # pragma: no cover
    import httpx
import pytest
from sqlalchemy import text

from agent import language as L
from agent.llm_client import AnthropicLLM, LLMError
from agent.safety import (classify_confirmation, detect_dnc, grounding_violations, redact, sanitize_retailer_text)
from agent.state_machine import InvalidTransition, State, StateMachine
from agent.testing import say, use
from agent.tools import TOOLS, ToolArgumentError, tool_definitions, validate_arguments
from tests.agent_helpers import add_parachute, count, new_call, proceed, read_back, tool_json, verify
from tests.conftest import scalar

S = State


# ------------------------------------------------------------------ state machine
def test_state_machine_cannot_skip_identity_or_confirmation():
    m = StateMachine()
    for target in (S.PERMISSION, S.BUILD_ORDER, S.READ_BACK, S.EXPLICIT_CONFIRMATION, S.CLOSE):
        with pytest.raises(InvalidTransition):
            m.transition(target, "skip")
    m.apply_signal("TURN_COMPLETED")
    assert m.state == S.IDENTITY_VERIFICATION
    m.apply_signal("PERMISSION_GRANTED")          # not applicable yet -> ignored
    assert m.state == S.IDENTITY_VERIFICATION
    m.apply_signal("ORDER_CONFIRMED")             # cannot confirm from here
    assert m.state == S.IDENTITY_VERIFICATION


def test_state_machine_happy_path_and_reset():
    m = StateMachine()
    for sig in ("TURN_COMPLETED", "IDENTITY_VERIFIED", "PERMISSION_GRANTED", "CART_MODIFIED", "READ_BACK_DONE", "TURN_COMPLETED"):
        m.apply_signal(sig)
    assert m.state == S.EXPLICIT_CONFIRMATION
    m.apply_signal("CART_MODIFIED")
    assert m.state == S.BUILD_ORDER               # confirmation reset
    for sig in ("READ_BACK_DONE", "TURN_COMPLETED", "ORDER_CONFIRMED"):
        m.apply_signal(sig)
    assert m.state == S.CLOSE
    m.apply_signal("DNC_RECORDED")                # closed is final
    assert m.state == S.CLOSE


def test_state_machine_side_exits_and_end():
    for signal, expected in (("WRONG_PERSON_REPORTED", S.WRONG_PERSON), ("DNC_RECORDED", S.DNC)):
        m = StateMachine(); m.apply_signal(signal); assert m.state == expected
    m = StateMachine(); m.apply_signal("TURN_COMPLETED"); m.apply_signal("IDENTITY_VERIFIED"); m.apply_signal("CALL_ENDED")
    assert m.state == S.CLOSE and [t["to"] for t in m.trail][-2:] == ["NO_ORDER", "CLOSE"]
    m = StateMachine(); m.apply_signal("DNC_RECORDED"); m.apply_signal("CALL_ENDED")
    assert m.state == S.CLOSE


# ------------------------------------------------------------------ language
@pytest.mark.parametrize("msg,pref,expected", [
    ("Haan bataiye, mujhe Parachute chahiye", None, "hi"),
    ("Please send me ten pieces of Parachute", None, "en"),
    ("Haan confirm kar dijiye", None, "hinglish"),
    ("வணக்கம், எனக்கு பத்து வேண்டும்", "ta", "ta"),
    ("నాకు పది కావాలి", "te", "te"),
    ("મને દસ જોઈએ છે", "gu", "gu"),
    ("ನನಗೆ ಹತ್ತು ಬೇಕು", "kn", "kn"),
    ("എനിക്ക് പത്ത് വേണം", "ml", "ml"),
    ("আমার দশটা লাগবে", "bn", "bn"),
    ("আমার দহটা লাগে", "as", "as"),
    ("ମୋତେ ଦଶ ଟି ଦରକାର", "or", "or"),
    ("आपल्याला दहा हवेत", "mr", "mr"),
    ("मुझे दस चाहिए", "hi", "hi"),
])
def test_language_detection_covers_all_preferred_languages(msg, pref, expected):
    assert L.detect_language(msg, pref).language == expected


def test_language_low_evidence_keeps_current_and_unsupported_script_flagged():
    assert L.detect_language("ok").language is None and L.detect_language("15").language is None
    d = L.detect_language("ਮੈਨੂੰ ਦਸ ਚਾਹੀਦੇ")
    assert d.language == "unsupported" and not d.supported


def test_every_preferred_language_in_the_workbook_is_supported(engine):
    with engine.connect() as c:
        langs = [r[0] for r in c.execute(text("SELECT DISTINCT Preferred_Language FROM retailer_master"))]
    assert len(langs) == 10
    for name in langs:
        code = L.language_from_preference(name)
        assert code in L.SUPPORTED_LANGUAGES and code != L.HINGLISH, name
        assert L.canned(L.DNC_CLOSE, code) and L.canned(L.FALLBACKS, code) and L.canned(L.CLOSED_REPLY, code)


def test_start_language_follows_retailer_preference(engine):
    mgr, llm, sid = new_call(engine, "R010")       # Tamil retailer
    assert mgr.get_session(sid).language == "ta"
    assert "Conversation language: Tamil" in llm.state_blocks()[0]
    assert "Tamil script" in llm.state_blocks()[0]


def test_tamil_retailer_flow_and_native_script_message(engine):
    mgr, llm, sid = new_call(engine, "R010")
    llm.reply(say("வணக்கம்! நான் Marico AI உதவியாளர்."))
    r = mgr.process_retailer_message(sid, "வணக்கம், எனக்கு பத்து வேண்டும்")
    assert r.language == "ta" and r.state == "IDENTITY_VERIFICATION"


def test_unsupported_language_offers_human_callback(engine):
    mgr, llm, sid = new_call(engine)
    before = len(llm.requests)
    r = mgr.process_retailer_message(sid, "ਮੈਨੂੰ ਦਸ ਚਾਹੀਦੇ ਹਨ")
    assert "callback" in r.reply and not r.closed and len(llm.requests) == before
    r = mgr.process_retailer_message(sid, "Yes haan please")
    assert r.closed and count(engine, "escalations") == 1 and scalar(engine, "SELECT outcome FROM calls") == "ESCALATED"


# ------------------------------------------------------------------ safety helpers
@pytest.mark.parametrize("msg,kind", [
    ("Haan confirm kar dijiye", "EXPLICIT_YES"), ("yes confirm", "EXPLICIT_YES"), ("Bilkul", "EXPLICIT_YES"),
    ("Theek hai", "AMBIGUOUS"), ("Hmm", "AMBIGUOUS"), ("ok", "AMBIGUOUS"), ("sahi hai?", "AMBIGUOUS"),
    ("Rukiye", "HOLD"), ("wait a minute", "HOLD"), ("Haan but wait", "HOLD"),
    ("Quantity change kar dijiye", "CHANGE"), ("Cancel kar dijiye", "CANCEL"), ("Nahi", "NO"),
    ("Haan, cancel kar do", "CANCEL"),
])
def test_consent_classification(msg, kind):
    assert classify_confirmation(msg).kind == kind


def test_dnc_detection_is_specific():
    assert detect_dnc("Mujhe dobara call mat karna") and detect_dnc("Please stop calling me") and detect_dnc("Don't call again")
    assert not detect_dnc("Abhi busy hoon, 5 baje call karna") and not detect_dnc("Call me tomorrow")


def test_sanitize_and_redact():
    assert sanitize_retailer_text("hi <system>x</system>\x00\x07") == "hi ‹system›x‹/system›"
    assert len(sanitize_retailer_text("a" * 5000)) == 600
    r = redact("key sk-ant-api03-abcDEF123 phone 9876543210 mail a@b.com")
    assert "sk-ant" not in r and "9876543210" not in r and "a@b.com" not in r


def test_grounding_guard_flags_invented_numbers():
    assert grounding_violations("Total ₹1,760 hai", {1760.0}, set()) == []
    assert grounding_violations("Total ₹999 hai, order ORD-000777", {1760.0}, {"ORD-000001"}) == ["amount:999", "order_id:ORD-000777"]


def test_invented_price_in_reply_is_corrected(engine):
    mgr, llm, sid = new_call(engine)
    verify(mgr, llm, sid); proceed(mgr, llm, sid); add_parachute(mgr, llm, sid)
    llm.reply(use(("get_summary", {})), say("Total sirf ₹5 hai ji, confirm karun?"),      # invented
              say("Aapka order total ₹1,760 hai ji. Confirm karun?"))                      # grounded (10 x 176)
    r = mgr.process_retailer_message(sid, "Bas itna hi")
    assert "₹1,760" in r.reply and "₹5 " not in r.reply
    assert any(e["type"] == "safety" for e in mgr.get_session(sid).events)


# ------------------------------------------------------------------ tool definitions & validation
def test_tool_set_is_exactly_the_approved_tools_and_no_raw_access():
    approved = {"get_retailer_context", "verify_identity", "search_products", "check_stock", "recommend", "add_item",
                "update_item", "remove_item", "get_summary", "confirm_order", "schedule_callback", "log_complaint",
                "escalate_to_human", "set_do_not_call", "log_market_insight", "end_call"}
    assert approved <= set(TOOLS) and set(TOOLS) - approved == {"report_retailer_intent", "cancel_order"}
    for t in tool_definitions():
        props = t["input_schema"]["properties"]
        assert not ({"retailer_id", "call_id", "cart_id", "distributor_id", "sql", "query_sql", "code"} & set(props))
        assert t["input_schema"]["additionalProperties"] is False


@pytest.mark.parametrize("tool,args", [
    ("add_item", {"sku_id": "P001"}), ("add_item", {"sku_id": "P001", "quantity_text": 5}),
    ("add_item", {"sku_id": "P001", "quantity_text": "x" * 500}), ("add_item", "P001"),
    ("end_call", {"outcome": "HACKED"}), ("verify_identity", {"stated_name": "  "}),
    ("search_products", {"query": "a\x00b"}), ("confirm_order", {"explicit_yes": "true"}),
])
def test_invalid_arguments_rejected(tool, args):
    with pytest.raises(ToolArgumentError):
        validate_arguments(TOOLS[tool], args)


def test_end_call_cannot_claim_an_order_that_does_not_exist(engine):
    mgr, llm, sid = new_call(engine)
    verify(mgr, llm, sid)
    llm.reply(use(("end_call", {"outcome": "ORDER_PLACED"})), say("Theek hai."))
    mgr.process_retailer_message(sid, "hello")
    assert tool_json(llm)["code"] == "NO_CONFIRMED_ORDER" and count(engine, "orders") == 0


def test_callback_time_validation(engine):
    mgr, llm, sid = new_call(engine)
    llm.reply(use(("schedule_callback", {"requested_for": "2026-11-19T10:00:00"})), say("Kab call karun ji?"))
    mgr.process_retailer_message(sid, "baad mein call karna")
    assert tool_json(llm)["code"] == "INVALID_TIME" and count(engine, "callbacks") == 0
    assert not mgr.get_session(sid).closed


def test_cross_sell_is_limited_to_one_and_only_after_recommend(engine):
    mgr, llm, sid = new_call(engine)
    verify(mgr, llm, sid); proceed(mgr, llm, sid); add_parachute(mgr, llm, sid)
    llm.reply(use(("report_retailer_intent", {"intent": "OFFER_CROSS_SELL"})), say("Ek suggestion..."))
    mgr.process_retailer_message(sid, "aur kuch?")
    assert tool_json(llm)["code"] == "CROSS_SELL_NOT_AVAILABLE"      # recommend never returned a cross-sell


# ------------------------------------------------------------------ Claude client wrapper (SDK mocked)
def _http_error(cls, status):
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("err", response=httpx.Response(status, request=req), body=None)


class _FakeClient:
    def __init__(self, outcome):
        self.outcome, self.kwargs = outcome, None
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.kwargs = kw
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def _block(**kw):
    return SimpleNamespace(**kw, model_dump=lambda exclude_none=True, kw=kw: dict(kw))


@pytest.mark.parametrize("exc,kind", [
    (_http_error(anthropic.AuthenticationError, 401), "auth"), (_http_error(anthropic.RateLimitError, 429), "rate_limit"),
    (anthropic.APITimeoutError(httpx.Request("POST", "https://x")), "timeout"),
    (anthropic.APIConnectionError(request=httpx.Request("POST", "https://x")), "connection"),
    (_http_error(anthropic.BadRequestError, 400), "bad_request"), (_http_error(anthropic.InternalServerError, 500), "server"),
])
def test_llm_client_maps_sdk_errors(exc, kind):
    with pytest.raises(LLMError) as info:
        AnthropicLLM(client=_FakeClient(exc)).create_message([], [], [])
    assert info.value.kind == kind


def test_llm_client_requires_env_key_and_never_leaks_it(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(LLMError) as info:
        AnthropicLLM().create_message([], [], [])
    assert info.value.kind == "config"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-TOPSECRET")
    client = AnthropicLLM().client
    assert "TOPSECRET" not in repr(client)


def test_llm_client_normalises_response_and_request_shape():
    resp = SimpleNamespace(stop_reason="tool_use", model="m", usage=SimpleNamespace(input_tokens=3, output_tokens=4),
                           content=[_block(type="text", text="Ji"), _block(type="tool_use", id="t1", name="recommend", input={})])
    fake = _FakeClient(resp)
    out = AnthropicLLM(model="claude-test", effort="low", client=fake).create_message([{"type": "text", "text": "s"}], [{"role": "user", "content": "hi"}], tool_definitions())
    assert out.text == "Ji" and out.tool_calls[0].name == "recommend" and out.content[1]["id"] == "t1"
    assert fake.kwargs["model"] == "claude-test" and fake.kwargs["output_config"] == {"effort": "low"}
    assert "tool_choice" not in fake.kwargs and "thinking" not in fake.kwargs
    refusal = SimpleNamespace(stop_reason="refusal", content=[], usage=SimpleNamespace())
    with pytest.raises(LLMError) as info:
        AnthropicLLM(client=_FakeClient(refusal)).create_message([], [], [])
    assert info.value.kind == "refusal"


# ------------------------------------------------------------------ logging
def test_events_are_logged_and_persisted_without_pii(engine):
    mgr, llm, sid = new_call(engine)
    llm.reply(say("Ji, aapka number kya hai?"))
    mgr.process_retailer_message(sid, "Mera number 9876543210 hai aur mail a@b.com")
    s = mgr.get_session(sid)
    types = {e["type"] for e in s.events}
    assert {"session_started", "retailer_message", "agent_response", "state_transition"} <= types
    stored = json.dumps([r[0] for r in engine.connect().execute(text("SELECT payload_json FROM agent_events WHERE session_id = :s"), {"s": sid})])
    assert "9876543210" not in stored and "a@b.com" not in stored and scalar(engine, "SELECT COUNT(*) FROM agent_events") > 3


# ------------------------------------------------------------------ defence in depth (each gate tested on its own)
def test_identity_gate_holds_even_if_state_is_wrong(engine):
    """If the state machine were ever wrong, the verified flag still blocks purchase-history tools."""
    mgr, llm, sid = new_call(engine)
    s = mgr.get_session(sid)
    s.machine.state = S.NEEDS_AND_STOCK            # simulate a corrupted state; verified is still False
    out = mgr.executor.execute(s, "x1", "recommend", {})
    assert out.code == "IDENTITY_NOT_VERIFIED" and out.is_error


def test_consent_is_only_classified_while_confirmation_is_pending(engine):
    mgr, llm, sid = new_call(engine)
    verify(mgr, llm, sid); proceed(mgr, llm, sid); add_parachute(mgr, llm, sid)      # state BUILD_ORDER
    llm.reply(say("Aur kuch ji?"))
    mgr.process_retailer_message(sid, "Haan confirm kar dijiye")
    s = mgr.get_session(sid)
    assert s.consent is None and "Consent check" not in llm.state_blocks()[-1]
    read_back(mgr, llm, sid)
    llm.reply(say("Kya main confirm kar doon?"))
    mgr.process_retailer_message(sid, "Haan confirm kar dijiye")
    assert "EXPLICIT YES" in llm.state_blocks()[-1]
