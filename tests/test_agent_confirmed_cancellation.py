"""A retailer asks to cancel an already CONFIRMED order: escalate to a human, never cancel, never duplicate.

Mocked model only. Confirmed-order cancellation and stock release are deliberately NOT implemented.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from agent import language as L
from agent.testing import say, use
from engine import inventory_service, operations
from tests.agent_helpers import NOW, count, new_call, to_confirmation
from tests.conftest import OTHER_RETAILER, RETAILER, scalar

PREFIX = "CONFIRMED_ORDER_CANCELLATION | order="


def confirmed_call(engine):
    mgr, llm, sid = to_confirmation(engine)
    llm.reply(use(("confirm_order", {})), say("Order confirm ho gaya ji."))
    mgr.process_retailer_message(sid, "Haan confirm kar dijiye")
    s = mgr.get_session(sid)
    assert s.order_id and s.closed
    return mgr, llm, sid, s


def snapshot(engine):
    with engine.connect() as c:
        return {t: c.execute(text(q)).all() for t, q in {
            "orders": "SELECT * FROM orders", "lines": "SELECT * FROM order_lines",
            "carts": "SELECT cart_id, status, version FROM carts",
            "reservations": "SELECT * FROM inventory_reservations"}.items()}


def escalations(engine):
    with engine.connect() as c:
        return c.execute(text("SELECT retailer_id, call_id, source, reason, status FROM escalations")).all()


def test_cancel_request_creates_one_escalation_with_order_and_request(engine):
    mgr, llm, sid, s = confirmed_call(engine)
    before, calls = snapshot(engine), len(llm.requests)
    r = mgr.process_retailer_message(sid, "Cancel kar dijiye")
    rows = escalations(engine)
    assert len(rows) == 1
    retailer, call_id, source, reason, status = rows[0]
    assert retailer == RETAILER and call_id == s.call_id and status == "OPEN" and source == "OTHER"
    assert reason.startswith(f"{PREFIX}{s.order_id} |") and "Cancel kar dijiye" in reason
    assert len(llm.requests) == calls                                       # deterministic: model not consulted
    assert snapshot(engine) == before                                       # NOTHING cancelled or released
    assert scalar(engine, "SELECT status FROM carts") == "CONFIRMED"
    assert inventory_service.check_stock("D001", "P001", engine, now=NOW).reserved_units == 10


def test_reply_is_honest_polite_and_names_the_order(engine):
    mgr, llm, sid, s = confirmed_call(engine)
    r = mgr.process_retailer_message(sid, "Cancel kar dijiye")
    assert s.order_id in r.reply and "representative" in r.reply and "nahi kar sakta" in r.reply
    assert "cancel kar diya" not in r.reply.lower() and "cancelled" not in r.reply.lower()
    # English retailer
    mgr2, llm2, sid2, s2 = confirmed_call_en(engine)
    r2 = mgr2.process_retailer_message(sid2, "Please cancel my order")
    assert "cannot cancel it here" in r2.reply and "representative" in r2.reply and s2.order_id in r2.reply


def confirmed_call_en(engine):
    mgr, llm, sid = to_confirmation(engine, "R003", "Friends Provisions")
    llm.reply(use(("confirm_order", {})), say("Done."))
    mgr.process_retailer_message(sid, "Yes, confirm it")
    s = mgr.get_session(sid)
    assert s.order_id
    return mgr, llm, sid, s


def test_repeated_requests_do_not_duplicate(engine):
    mgr, llm, sid, s = confirmed_call(engine)
    replies = [mgr.process_retailer_message(sid, m).reply for m in ("Cancel kar dijiye", "Please cancel it", "order radd karo", "cancel cancel")]
    assert len(escalations(engine)) == 1 and len(set(replies)) == 1
    assert "Cancel kar dijiye" in escalations(engine)[0][3]                    # first request is the one recorded
    assert mgr.get_session(sid).cancel_escalation_id == scalar(engine, "SELECT escalation_id FROM escalations")
    events = [e["data"]["change"] for e in s.events if e["type"] == "order_change" and "cancellation" in e["data"].get("change", "")]
    assert events == ["confirmed_order_cancellation_escalated"] + ["confirmed_order_cancellation_repeat"] * 3


def test_engine_function_is_idempotent_and_per_order(engine):
    mgr, llm, sid, s = confirmed_call(engine)
    a = operations.request_confirmed_order_cancellation(RETAILER, s.order_id, "cancel", s.call_id, engine, NOW)
    b = operations.request_confirmed_order_cancellation(RETAILER, s.order_id, "cancel again", s.call_id, engine, NOW)
    assert a.code == "ESCALATED" and not a.data["duplicate"] and a.data["order_cancelled"] is False
    assert b.code == "ALREADY_ESCALATED" and b.data["escalation_id"] == a.data["escalation_id"] and b.ok
    assert count(engine, "escalations") == 1
    # a different order of the same retailer gets its own escalation
    mgr2, llm2, sid2, s2 = confirmed_call_second_order(engine)
    assert s2.order_id != s.order_id
    c = operations.request_confirmed_order_cancellation(RETAILER, s2.order_id, "cancel", s2.call_id, engine, NOW)
    assert c.code == "ESCALATED" and count(engine, "escalations") == 2


def confirmed_call_second_order(engine):
    mgr, llm, sid = to_confirmation(engine)
    llm.reply(use(("confirm_order", {})), say("Order confirm."))
    mgr.process_retailer_message(sid, "Haan confirm kar dijiye")
    return mgr, llm, sid, mgr.get_session(sid)


def test_engine_rejects_unknown_or_foreign_orders(engine):
    mgr, llm, sid, s = confirmed_call(engine)
    for retailer, order in ((OTHER_RETAILER, s.order_id), (RETAILER, "ORD-999999"), (RETAILER, "x' OR 1=1 --"), (RETAILER, None)):
        res = operations.request_confirmed_order_cancellation(retailer, order, "cancel", None, engine, NOW)
        assert not res.ok and res.code == "ORDER_NOT_FOUND"
    assert count(engine, "escalations") == 0


def test_phone_numbers_in_the_request_are_redacted_in_the_record(engine):
    mgr, llm, sid, s = confirmed_call(engine)
    mgr.process_retailer_message(sid, "Cancel kar dijiye, mujhe 9876543210 pe call karo")
    assert "9876543210" not in escalations(engine)[0][3] and "Cancel kar dijiye" in escalations(engine)[0][3]


def test_other_messages_after_confirmation_do_not_escalate(engine):
    mgr, llm, sid, s = confirmed_call(engine)
    r = mgr.process_retailer_message(sid, "Dhanyavaad ji")
    assert count(engine, "escalations") == 0 and ("samapt" in r.reply or "end ho" in r.reply)


def test_cancel_before_confirmation_still_uses_the_normal_cancel_path(engine):
    mgr, llm, sid = to_confirmation(engine)                                   # read back, not yet confirmed
    llm.reply(use(("cancel_order", {})), say("Theek hai ji, order cancel kar diya."))
    before = len(llm.requests)
    r = mgr.process_retailer_message(sid, "Cancel kar dijiye")
    assert len(llm.requests) > before and count(engine, "escalations") == 0     # model handled it; no escalation
    assert scalar(engine, "SELECT status FROM carts") == "CANCELLED" and count(engine, "orders") == 0


def test_escalation_failure_never_claims_cancellation(engine, monkeypatch):
    mgr, llm, sid, s = confirmed_call(engine)
    monkeypatch.setattr(operations, "request_confirmed_order_cancellation",
                        lambda *a, **k: operations.Result(False, "ORDER_NOT_FOUND", "x"))
    r = mgr.process_retailer_message(sid, "Cancel kar dijiye")
    assert "cancel kar diya" not in r.reply.lower() and s.cancel_escalation_id is None
    assert scalar(engine, "SELECT status FROM carts") == "CONFIRMED"


@pytest.mark.parametrize("code", sorted(L.SUPPORTED_LANGUAGES))
def test_reply_exists_in_every_language_and_never_claims_cancellation(code):
    reply = L.cancel_confirmed_reply(code, "ORD-000042")
    assert "ORD-000042" in reply and "{oid}" not in reply
    if code in L.REGIONAL:
        assert "cannot cancel it here" in reply                                # English fallback tail for safety
