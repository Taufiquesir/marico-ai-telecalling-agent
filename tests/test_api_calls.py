"""Phase 3 backend: REST endpoints, WebSocket protocol, speech gates, connection handling, isolation.

External speech providers and the model are mocked. Nothing here proves real microphone/speaker behaviour.
"""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text

from agent.llm_client import AnthropicLLM
from api.app import create_app
from tests.agent_helpers import NOW, count
from tests.api_helpers import (BrowserTTS, GREET, MockSTT, MockTTS, drain, make_client, recv_until, say, send_text, start,
                               use, wait_for)
from tests.conftest import scalar
from voice.stt.base import STTError, STTResult
from voice.tts.base import TTSError

VERIFY = [use(("verify_identity", {"stated_name": "Modern Kirana Store"})), say("Dhanyavaad ji. Kya abhi samay hai?")]
PROCEED = [use(("report_retailer_intent", {"intent": "PROCEED"})), say("Ji, kya chahiye?")]
ADD = [use(("search_products", {"query": "Parachute 500 ml"}), ("add_item", {"sku_id": "P001", "quantity_text": "das"})),
       say("Das pieces add kar diye ji. Aur kuch?")]
SUMMARY = [use(("get_summary", {})), say("Aapka order total ₹1,760 hai. Kya main confirm kar doon?")]
CONFIRM = [use(("confirm_order", {})), say("Dhanyavaad ji, order ho gaya.")]


# ------------------------------------------------------------------ REST: creation, validation
def test_start_call_creates_isolated_session_in_profile_language(engine):
    with make_client(engine)[0] as c:
        body = start(c)
        assert len(body["call_id"]) == 32 and body["language"] == "hi" and body["greeting"] == GREET
        assert body["voice_tier"] == "initial" and body["speech_lang"] == "hi-IN" and body["stt"]["provider"] == "mock" and body["tts"]["provider"] == "browser"
        assert count(engine, "calls", "retailer_id = 'R002'") == 1
        assert c.get(f"/calls/{body['call_id']}/status").json()["state"] == "IDENTITY_VERIFICATION"


@pytest.mark.parametrize("payload,status", [
    ({"retailer_id": "R9999999"}, 422), ({"retailer_id": "x; DROP TABLE"}, 422), ({}, 422),
    ({"retailer_id": "R002", "mode": "phone"}, 422), ({"retailer_id": "R002", "extra": 1}, 422),
    ({"retailer_id": "R777"}, 404), ({"retailer_id": "R001"}, 409)])          # R001 = do-not-call
def test_start_validation(engine, payload, status):
    with make_client(engine)[0] as c:
        assert c.post("/calls/start", json=payload).status_code == status
        assert count(engine, "calls") == 0


def test_unknown_or_malformed_call_ids(engine):
    with make_client(engine)[0] as c:
        assert c.get("/calls/" + "0" * 32 + "/status").status_code == 404
        assert c.get("/calls/not-an-id/transcript").status_code == 422
        assert c.post("/calls/end", json={"call_id": "../etc"}).status_code == 422


def test_start_refused_when_llm_key_missing(engine, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    app = create_app(engine=engine, llm=AnthropicLLM(), stt=MockSTT(), tts=BrowserTTS(), clock=lambda: NOW)
    from starlette.testclient import TestClient
    with TestClient(app) as c:
        r = c.post("/calls/start", json={"retailer_id": "R002"})
        assert r.status_code == 503 and r.json()["error"]["code"] == "LLM_NOT_CONFIGURED" and count(engine, "calls") == 0
        assert c.get("/health").json()["llm_configured"] is False


def test_retailer_list_for_dashboard(engine):
    with make_client(engine)[0] as c:
        rows = c.get("/retailers").json()
        assert len(rows) == 100
        r1 = next(r for r in rows if r["retailer_id"] == "R001")
        assert r1["do_not_call"] is True and {"name", "preferred_language", "distributor_id"} <= set(r1)


def test_language_comes_from_retailer_profile(engine):
    c, llm, _ = make_client(engine)
    with c:
        tamil = start(c, "R010")
        assert tamil["language"] == "ta" and tamil["voice_tier"] == "unverified" and "not verified" in tamil["note"]
        llm.reply(say("Namaste ji"))
        assert start(c, "R003")["language"] == "hi"


# ------------------------------------------------------------------ WebSocket protocol
def test_websocket_ready_resync_and_bad_connections(engine):
    with make_client(engine)[0] as c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ready = ws.receive_json()
            assert ready["type"] == "ready" and ready["transcript"][0]["text"] == GREET
            assert ready["snapshot"]["status"]["connected"] is True
        with pytest.raises(Exception):
            with c.websocket_connect("/calls/" + "a" * 32 + "/stream"):
                pass
        with pytest.raises(Exception):
            with c.websocket_connect(f"/calls/{cid}/stream", headers={"origin": "https://evil.example"}):
                pass
        with c.websocket_connect(f"/calls/{cid}/stream", headers={"origin": "http://testserver"}) as ws:     # same origin as Host
            assert ws.receive_json()["type"] == "ready"
        with c.websocket_connect(f"/calls/{cid}/stream", headers={"origin": "http://localhost:5173"}) as ws:  # configured dev origin
            assert ws.receive_json()["type"] == "ready"


def test_text_turn_updates_transcript_cart_and_tools(engine):
    c, llm, _ = make_client(engine, [*VERIFY, *PROCEED, *ADD])
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            for i, line in enumerate(("Modern Kirana Store se bol raha hoon", "Haan bataiye", "Parachute 500 ml das chahiye")):
                send_text(ws, line, f"m{i}")
                events = drain(ws)
            kinds = [e["type"] for e in events]
            assert kinds == ["transcript", "agent_thinking", "transcript", "snapshot"]
            snap = events[-1]["snapshot"]
            assert snap["cart"]["lines"][0]["sku_id"] == "P001" and snap["cart"]["order_value_inr"] == 1760.0
            assert snap["cart"]["lines"][0]["stock_ok"] is True and snap["status"]["state"] == "BUILD_ORDER"
            assert [t["tool"] for t in snap["tools"]][-2:] == ["search_products", "add_item"]
            assert events[2]["entry"]["tts"] == "browser" and events[2]["entry"]["speech_lang"] == "hi-IN"
        t = c.get(f"/calls/{cid}/transcript").json()["transcript"]
        assert [e["speaker"] for e in t][:3] == ["agent", "retailer", "agent"] and all("ts" in e for e in t)


def test_duplicate_messages_are_ignored(engine):
    c, llm, _ = make_client(engine, VERIFY)
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            send_text(ws, "Modern Kirana Store se bol raha hoon", "same-id"); drain(ws)
            send_text(ws, "Modern Kirana Store se bol raha hoon", "same-id")
            assert recv_until(ws, "duplicate_ignored")[0]["id"] == "same-id"
        t = c.get(f"/calls/{cid}/transcript").json()["transcript"]
        assert sum(e["speaker"] == "retailer" for e in t) == 1 and len(llm.requests) == 3     # greeting + verify + reply


def test_repeated_recognition_of_the_same_words_is_not_processed_twice(engine):
    c, llm, _ = make_client(engine, VERIFY)
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            send_text(ws, "Modern Kirana Store se bol raha hoon", "a", source="browser_stt"); drain(ws)
            send_text(ws, "Modern  Kirana Store se bol raha hoon!", "b", source="browser_stt")
            assert recv_until(ws, "duplicate_ignored")[0]["reason"] == "repeated_recognition"
        assert sum(e["speaker"] == "retailer" for e in c.get(f"/calls/{cid}/transcript").json()["transcript"]) == 1


# ------------------------------------------------------------------ audio / STT
def audio_turn(ws, mime="audio/webm;codecs=opus", size=4000, msg_id="aud1"):
    ws.send_json({"type": "audio_start", "mime": mime})
    ws.send_bytes(b"\x01" * (size // 2)); ws.send_bytes(b"\x02" * (size // 2))
    ws.send_json({"type": "audio_end", "id": msg_id})


def test_audio_is_buffered_transcribed_and_answered(engine):
    stt = MockSTT(STTResult("Modern Kirana Store se bol raha hoon", 0.93, "hi", "mock"))
    c, llm, _ = make_client(engine, VERIFY, stt=stt)
    with c:
        cid = start(c, mode="voice")["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            audio_turn(ws)
            events = drain(ws)
        assert stt.calls == [(4000, "audio/webm;codecs=opus", "hi")]                     # whole buffer, session language
        ret = next(e["entry"] for e in events if e["type"] == "transcript" and e["entry"]["speaker"] == "retailer")
        assert ret["confidence"] == 0.93 and ret["source"] == "stt:mock"
        assert c.get(f"/calls/{cid}/status").json()["identity_verified"] is True


def test_stt_failure_is_reported_and_nothing_reaches_the_agent(engine):
    stt = MockSTT(STTError("timeout", retryable=True), STTError("provider"))
    c, llm, _ = make_client(engine, stt=stt)
    with c:
        cid = start(c, mode="voice")["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            audio_turn(ws, msg_id="a1")
            err = recv_until(ws, "error")[0]
            assert err["code"] == "stt_failed" and err["kind"] == "timeout" and err["recoverable"] is True
            audio_turn(ws, msg_id="a2")
            assert recv_until(ws, "error")[0]["kind"] == "provider"
            send_text(ws, "Modern Kirana Store", "t1")                                     # text fallback still possible
            llm.reply(*VERIFY[1:])
        assert len(llm.requests) >= 1 and sum(e["speaker"] == "retailer" for e in c.get(f"/calls/{cid}/transcript").json()["transcript"]) <= 1


def test_server_stt_unavailable_short_and_oversized_audio(engine, monkeypatch):
    from voice.stt.browser import BrowserSTT
    c, llm, app = make_client(engine, stt=BrowserSTT())
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            audio_turn(ws)
            assert recv_until(ws, "error")[0]["code"] == "stt_unavailable"
    stt = MockSTT()
    monkeypatch.setattr("voice.config.MAX_AUDIO_BYTES", 5000)
    c2, llm2, _ = make_client(engine, stt=stt)
    with c2:
        cid = start(c2, "R003", "voice")["call_id"]
        with c2.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            audio_turn(ws, size=100, msg_id="s")
            assert recv_until(ws, "no_speech")[0]["type"] == "no_speech"
            audio_turn(ws, size=9000, msg_id="big")
            assert recv_until(ws, "error")[0]["code"] == "audio_too_long"
        assert stt.calls == []


def test_low_confidence_asks_for_repetition_and_is_not_sent_to_agent(engine):
    stt = MockSTT(STTResult("das petti parachute", 0.31, "hi", "mock"))
    c, llm, _ = make_client(engine, stt=stt)
    with c:
        cid = start(c, mode="voice")["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            audio_turn(ws)
            recv_until(ws, "transcript"); recv_until(ws, "transcript")        # retailer line, then the "please repeat" prompt
        t = c.get(f"/calls/{cid}/transcript").json()["transcript"]
        assert t[1]["rejected"] == "low_confidence" and t[2]["system"] is True and "dobara" in t[2]["text"]
        assert len(llm.requests) == 1                                                       # only the greeting call
        assert c.get(f"/calls/{cid}/status").json()["state"] == "IDENTITY_VERIFICATION"


def test_missing_confidence_is_never_invented(engine):
    stt = MockSTT(STTResult("Modern Kirana Store se bol raha hoon", None, "hi", "mock"), supports_confidence=False)
    c, llm, _ = make_client(engine, VERIFY, stt=stt)
    with c:
        cid = start(c, mode="voice")["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            audio_turn(ws)
            drain(ws)
        entry = c.get(f"/calls/{cid}/transcript").json()["transcript"][1]
        assert entry["confidence"] is None and "rejected" not in entry
        assert c.get(f"/calls/{cid}/status").json()["identity_verified"] is True


def test_unknown_confidence_zero_is_treated_as_missing(engine):
    c, llm, _ = make_client(engine, VERIFY)
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            send_text(ws, "Modern Kirana Store se bol raha hoon", "z", source="browser_stt", confidence=0)
            drain(ws)
        assert c.get(f"/calls/{cid}/transcript").json()["transcript"][1]["confidence"] is None


def test_confirmation_needs_higher_confidence_and_ambiguous_yes_never_confirms(engine):
    steps = [*VERIFY, *PROCEED, *ADD, *SUMMARY, use(("confirm_order", {})), say("Kya aap clearly haan bolenge?")]
    c, llm, _ = make_client(engine, steps)
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            for i, line in enumerate(("Modern Kirana Store", "Haan bataiye", "Parachute 500 ml das chahiye", "bas itna hi")):
                send_text(ws, line, f"p{i}"); drain(ws)
            assert c.get(f"/calls/{cid}/status").json()["state"] == "EXPLICIT_CONFIRMATION"
            send_text(ws, "haan confirm kar dijiye", "c1", source="browser_stt", confidence=0.70)   # < 0.80 gate
            assert recv_until(ws, "transcript")[0]["entry"]["speaker"] == "retailer"
            repeat = recv_until(ws, "transcript")[0]["entry"]
            assert repeat["system"] is True and repeat["why"] == "low_confidence"
            assert count(engine, "orders") == 0 and len(llm.steps) == 2                              # agent was not consulted
            send_text(ws, "Theek hai", "c2", source="browser_stt", confidence=0.99); drain(ws)       # confident but ambiguous
            assert count(engine, "orders") == 0
            assert c.get(f"/calls/{cid}/status").json()["state"] == "EXPLICIT_CONFIRMATION"


# ------------------------------------------------------------------ TTS
def test_tts_audio_is_delivered_as_base64(engine):
    tts = MockTTS()
    c, llm, _ = make_client(engine, VERIFY, tts=tts)
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            send_text(ws, "Modern Kirana Store", "t")
            ev = recv_until(ws, "agent_audio")[0]
            assert ev["mime"] == "audio/mpeg" and len(ev["audio_b64"]) > 10
        assert tts.calls[-1][1] == "hi"


def test_tts_failure_keeps_text_and_reports_recoverable_error(engine):
    c, llm, _ = make_client(engine, VERIFY, tts=MockTTS(fail=TTSError("timeout", retryable=True)))
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            send_text(ws, "Modern Kirana Store", "t")
            events = recv_until(ws, "snapshot")[1]
        err = next(e for e in events if e["type"] == "error")
        assert err["code"] == "tts_failed" and err["recoverable"] is True
        agent = next(e["entry"] for e in events if e["type"] == "transcript" and e["entry"]["speaker"] == "agent")
        assert agent["tts"] == "failed" and "Dhanyavaad" in agent["text"]
        assert c.get(f"/calls/{cid}/status").json()["identity_verified"] is True


def test_barge_in_drops_audio_that_was_still_being_produced(engine):
    from api.calls import CallService
    c, llm, app = make_client(engine, tts=MockTTS())
    with c:
        svc: CallService = app.state.service
        rec = svc.get(start(c)["call_id"])
        sent = []

        class FakeWS:
            async def send_json(self, ev): sent.append(ev)

        rec.ws = FakeWS()
        old_epoch = rec.epoch
        svc.barge_in(rec)
        asyncio.run(svc._agent_reply(rec, "Ji bataiye", "hi", old_epoch))
        assert [e["type"] for e in sent] == ["transcript", "audio_dropped"] and rec.transcript[-1]["tts"] == "interrupted"
        sent.clear()
        asyncio.run(svc._agent_reply(rec, "Ji bataiye", "hi", rec.epoch))
        assert [e["type"] for e in sent] == ["transcript", "agent_audio"]


# ------------------------------------------------------------------ call end, outcomes, orders
def test_end_call_persists_outcome_once_and_blocks_further_use(engine):
    c, llm, _ = make_client(engine)
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            r = c.post("/calls/end", json={"call_id": cid, "outcome": "NO_ORDER"})
            ended = recv_until(ws, "call_ended")[0]["summary"]
        assert r.status_code == 200 and r.json()["ended"] is True and ended["persisted"] is True
        assert scalar(engine, "SELECT outcome FROM calls") == "NO_ORDER" and count(engine, "call_summaries") == 1
        assert c.post("/calls/end", json={"call_id": cid}).status_code == 200                # idempotent
        assert count(engine, "call_summaries") == 1
        with pytest.raises(Exception):
            with c.websocket_connect(f"/calls/{cid}/stream"):
                pass
        assert c.get(f"/calls/{cid}/transcript").status_code == 200


def test_incomplete_conversation_creates_no_order(engine):
    c, llm, _ = make_client(engine, [*VERIFY, *PROCEED, *ADD, *SUMMARY])
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            for i, line in enumerate(("Modern Kirana Store", "Haan bataiye", "Parachute 500 ml das chahiye", "bas itna hi")):
                send_text(ws, line, f"i{i}"); drain(ws)
        order = c.get(f"/calls/{cid}/order").json()                                          # cart preview, no order yet
        assert order["status"] == "NO_CONFIRMED_ORDER" and order["order"] is None and order["cart"]["lines"][0]["quantity_units"] == 10
        c.post("/calls/end", json={"call_id": cid})
        assert count(engine, "orders") == 0 and scalar(engine, "SELECT status FROM carts") == "CANCELLED"
        assert scalar(engine, "SELECT outcome FROM calls") == "OTHER"


def test_reading_the_cart_for_the_dashboard_never_marks_it_as_read_back(engine):
    c, llm, _ = make_client(engine, [*VERIFY, *PROCEED, *ADD])
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            for i, line in enumerate(("Modern Kirana Store", "Haan bataiye", "Parachute 500 ml das chahiye")):
                send_text(ws, line, f"r{i}"); drain(ws)
        c.get(f"/calls/{cid}/order"); c.get(f"/calls/{cid}/status")
        assert scalar(engine, "SELECT COALESCE(summary_version, -1) != version FROM carts") == 1     # still not read back


def full_order(c, llm_steps=None):
    cid = start(c)["call_id"]
    with c.websocket_connect(f"/calls/{cid}/stream") as ws:
        ws.receive_json()
        for i, line in enumerate(("Modern Kirana Store", "Haan bataiye", "Parachute 500 ml das chahiye", "bas itna hi")):
            send_text(ws, line, f"f{i}"); drain(ws)
        send_text(ws, "Haan confirm kar dijiye", "f-confirm")
        ended, seen = recv_until(ws, "call_ended")
    final_snapshot = [e for e in seen if e["type"] == "snapshot"][-1]["snapshot"]
    assert final_snapshot["status"]["ended"] is True and final_snapshot["order"]["order_id"]     # UI gets the final order before the summary
    return cid, ended["summary"]


def test_confirmed_order_output_and_persistence(engine):
    c, llm, _ = make_client(engine, [*VERIFY, *PROCEED, *ADD, *SUMMARY, *CONFIRM])
    with c:
        cid, ended = full_order(c)
        out = c.get(f"/calls/{cid}/order").json()
        o = out["order"]
        assert out["status"] == "CONFIRMED" and o["status"] == "CONFIRMED" and o["retailer_id"] == "R002"
        assert o["distributor_id"] == "D001" and o["lines"] == [{"sku_id": "P001", "product_name": "Parachute Coconut Oil",
                                                                  "pack_size": "500 ml", "quantity_units": 10, "unit_price_inr": 176.0, "line_value_inr": 1760.0}]
        assert o["order_value_inr"] == 1760.0 and o["confirmation"]["explicit_consent"] is True
        assert ended["order"]["order_id"] == o["order_id"] and ended["ended"] is True
        assert count(engine, "orders") == 1 and scalar(engine, "SELECT outcome FROM calls") == "ORDER_PLACED"
        assert scalar(engine, "SELECT order_id FROM call_summaries") == o["order_id"]
        s = c.get(f"/calls/{cid}/status").json()
        assert s["ended"] and s["order_id"] == o["order_id"] and s["state"] == "CLOSE"
        c.post("/calls/end", json={"call_id": cid})                                         # no duplicate order or summary
        assert count(engine, "orders") == 1 and count(engine, "call_summaries") == 1


# ------------------------------------------------------------------ connection interruption
def test_dropped_connection_allows_reconnect_with_full_resync(engine):
    c, llm, _ = make_client(engine, [*VERIFY, *PROCEED])
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            send_text(ws, "Modern Kirana Store", "d1"); drain(ws)
        assert wait_for(lambda: c.get(f"/calls/{cid}/status").json()["connected"] is False)
        assert c.get(f"/calls/{cid}/status").json()["ended"] is False                       # grace period: call is kept
        with c.websocket_connect(f"/calls/{cid}/stream") as ws2:
            ready = ws2.receive_json()
            assert ready["resync"] is True and [t["speaker"] for t in ready["transcript"]] == ["agent", "retailer", "agent"]
            assert ready["snapshot"]["status"]["identity_verified"] is True
            send_text(ws2, "Modern Kirana Store", "d1")                                     # unacknowledged resend after reconnect
            assert recv_until(ws2, "duplicate_ignored")[0]["id"] == "d1"
            send_text(ws2, "Haan bataiye", "d2"); drain(ws2)
        assert c.get(f"/calls/{cid}/status").json()["state"] == "NEEDS_AND_STOCK"


def test_abandoned_call_is_closed_after_grace_without_creating_an_order(engine):
    c, llm, _ = make_client(engine, [*VERIFY, *PROCEED, *ADD], grace=0.3)
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            for i, line in enumerate(("Modern Kirana Store", "Haan bataiye", "Parachute 500 ml das chahiye")):
                send_text(ws, line, f"g{i}"); drain(ws)
        assert wait_for(lambda: c.get(f"/calls/{cid}/status").json()["ended"], 4)
        s = c.get(f"/calls/{cid}/status").json()
        assert s["ended_reason"] == "connection_lost" and count(engine, "orders") == 0
        assert scalar(engine, "SELECT status FROM carts") == "CANCELLED" and count(engine, "call_summaries") == 1


def test_reconnecting_inside_grace_cancels_the_timer(engine):
    c, llm, _ = make_client(engine, grace=0.5)
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
        with c.websocket_connect(f"/calls/{cid}/stream") as ws2:
            ws2.receive_json()
            import time; time.sleep(0.9)
            assert c.get(f"/calls/{cid}/status").json()["ended"] is False


# ------------------------------------------------------------------ text fallback & isolation
def test_text_mode_works_without_any_speech_provider(engine):
    from voice.stt.provider import DisabledSTT
    from voice.tts.provider import DisabledTTS
    c, llm, _ = make_client(engine, VERIFY, stt=DisabledSTT(), tts=DisabledTTS())
    with c:
        cid = start(c, mode="text")["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            send_text(ws, "Modern Kirana Store", "x1")
            events = drain(ws)
        agent = next(e["entry"] for e in events if e["type"] == "transcript" and e["entry"]["speaker"] == "agent")
        assert agent["tts"] == "none" and c.get(f"/calls/{cid}/status").json()["identity_verified"] is True


def test_language_switch_is_reflected_in_status_and_speech_language(engine):
    c, llm, _ = make_client(engine, [say("Sure, in English then. How can I help?")])
    with c:
        cid = start(c)["call_id"]
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ws.receive_json()
            send_text(ws, "Please speak in English, I would like to place an order", "e1")
            events = drain(ws)
        agent = next(e["entry"] for e in events if e["type"] == "transcript" and e["entry"]["speaker"] == "agent")
        assert agent["speech_lang"] == "en-IN" and c.get(f"/calls/{cid}/status").json()["language"] == "en"


def test_calls_are_isolated_from_each_other(engine):
    c, llm, _ = make_client(engine)
    with c:
        a = start(c, "R002")["call_id"]
        llm.reply(say("Namaste, kaun?"))                        # greeting for the second call
        b = start(c, "R003")["call_id"]
        llm.reply(*VERIFY, *PROCEED, *ADD)
        assert a != b
        with c.websocket_connect(f"/calls/{a}/stream") as wa, c.websocket_connect(f"/calls/{b}/stream") as wb:
            wa.receive_json(); wb.receive_json()
            for i, line in enumerate(("Modern Kirana Store", "Haan bataiye", "Parachute 500 ml das chahiye")):
                send_text(wa, line, f"A{i}"); drain(wa)
            sa, sb = c.get(f"/calls/{a}/status").json(), c.get(f"/calls/{b}/status").json()
            assert sa["state"] == "BUILD_ORDER" and sb["state"] == "IDENTITY_VERIFICATION" and sb["identity_verified"] is False
            assert c.get(f"/calls/{b}/order").json()["cart"]["lines"] == []
            assert len(c.get(f"/calls/{a}/transcript").json()["transcript"]) == 7
            assert len(c.get(f"/calls/{b}/transcript").json()["transcript"]) == 1
            c.post("/calls/end", json={"call_id": a})
            assert c.get(f"/calls/{b}/status").json()["ended"] is False
        assert scalar(engine, "SELECT COUNT(DISTINCT cart_id) FROM cart_items") == 1


# ------------------------------------------------------------------ demo path (R003, Hindi, text mode)
def test_demo_path_r003_text_call_to_saved_summary(engine):
    verify = [use(("verify_identity", {"stated_name": "Friends Provisions"})), say("Dhanyavaad ji. Kya abhi samay hai?")]
    c, llm, _ = make_client(engine, [*verify, *PROCEED, *ADD, *SUMMARY, *CONFIRM])
    with c:
        started = start(c, "R003")
        cid = started["call_id"]
        assert started["language"] == "hi" and started["retailer_id"] == "R003"
        with c.websocket_connect(f"/calls/{cid}/stream") as ws:
            ready = ws.receive_json()
            assert ready["type"] == "ready" and ready["transcript"][0]["text"] == GREET     # greeting
            for i, line in enumerate(("Friends Provisions", "Haan bataiye", "Parachute 500 ml das chahiye", "bas itna hi")):
                send_text(ws, line, f"d{i}")
                seen = drain(ws)
                assert any(e["type"] == "transcript" and e["entry"]["speaker"] == "agent" for e in seen)     # agent replies
            cart = c.get(f"/calls/{cid}/status").json()
            assert cart["order_id"] is None and count(engine, "orders") == 0                              # not confirmed yet
            send_text(ws, "Haan confirm kar dijiye", "d-confirm")
            ended, seen = recv_until(ws, "call_ended")
        snap = [e for e in seen if e["type"] == "snapshot"][-1]["snapshot"]
        assert snap["cart"]["lines"][0]["quantity_units"] == 10 and snap["cart"]["lines"][0]["unit_price_inr"] == 176.0
        order = c.get(f"/calls/{cid}/order").json()["order"]
        assert order["retailer_id"] == "R003" and order["order_value_inr"] == 1760.0
        assert scalar(engine, "SELECT retailer_id FROM call_summaries") == "R003"
        assert scalar(engine, "SELECT order_id FROM call_summaries") == order["order_id"]
        assert ended["summary"]["persisted"] is True and count(engine, "orders") == 1
