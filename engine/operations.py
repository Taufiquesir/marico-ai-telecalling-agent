"""Module 8 - Supporting operations. Every function writes a structured row and returns it."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, Engine, text

from datetime import timedelta

from config.business_rules import (CALL_OUTCOMES, CALLBACK_KIND_REQUESTED, CALLBACK_KIND_RETRY,
                                   CART_CANCELLED, CART_OPEN, COMPLAINT_CATEGORIES,
                                   NO_ANSWER_MAX_RETRIES, NO_ANSWER_RETRY_GAP_HOURS)
from engine.clock import fmt_ts, utc_now
from engine.db import default_engine, write_transaction
from engine.results import Result
from engine.retailer_service import is_do_not_call


def _retailer_exists(conn: Connection, retailer_id: str) -> bool:
    return isinstance(retailer_id, str) and conn.execute(
        text("SELECT 1 FROM retailer_master WHERE Retailer_ID = :r"), {"r": retailer_id}).first() is not None


def _call_ok(conn: Connection, call_id: int | None, retailer_id: str) -> bool:
    """A supplied call_id must exist and belong to this retailer."""
    if call_id is None:
        return True
    return conn.execute(text("SELECT 1 FROM calls WHERE call_id = :c AND retailer_id = :r"),
                        {"c": call_id, "r": retailer_id}).first() is not None


def _guard(conn: Connection, retailer_id: str, call_id: int | None) -> Result | None:
    if not _retailer_exists(conn, retailer_id):
        return Result(False, "UNKNOWN_RETAILER", "Retailer not found.")
    if not _call_ok(conn, call_id, retailer_id):
        return Result(False, "UNKNOWN_CALL", "Call does not exist or belongs to another retailer.")
    return None


def start_call(retailer_id: str, engine: Engine | None = None, now: datetime | None = None) -> Result:
    """Open a call record. Refused for unknown or do-not-call retailers."""
    now = now or utc_now()
    with write_transaction(engine or default_engine()) as conn:
        if not _retailer_exists(conn, retailer_id):
            return Result(False, "UNKNOWN_RETAILER", "Retailer not found.")
        if is_do_not_call(conn, retailer_id):
            return Result(False, "DO_NOT_CALL", "Retailer is on the do-not-call list; call blocked.")
        cur = conn.execute(text("INSERT INTO calls (retailer_id, started_at) VALUES (:r, :t)"),
                           {"r": retailer_id, "t": fmt_ts(now)})
        # Placing the call fulfils every callback/retry that was already due.
        conn.execute(text("UPDATE callbacks SET status = 'DONE' WHERE retailer_id = :r AND status = 'PENDING' "
                          "AND requested_for <= :t"), {"r": retailer_id, "t": fmt_ts(now)})
        return Result(True, "CALL_STARTED", "Call started.",
                      {"call_id": cur.lastrowid, "retailer_id": retailer_id, "started_at": fmt_ts(now)})


def end_call(call_id: int, outcome: str, notes: str | None = None, engine: Engine | None = None,
             now: datetime | None = None) -> Result:
    """Close a call with a controlled outcome code. Ending twice is rejected."""
    now = now or utc_now()
    if outcome not in CALL_OUTCOMES:
        return Result(False, "INVALID_OUTCOME", f"Outcome must be one of {list(CALL_OUTCOMES)}.")
    with write_transaction(engine or default_engine()) as conn:
        row = conn.execute(text("SELECT retailer_id, ended_at FROM calls WHERE call_id = :c"), {"c": call_id}).first()
        if row is None:
            return Result(False, "UNKNOWN_CALL", "Call not found.")
        if row[1] is not None:
            return Result(False, "CALL_ALREADY_ENDED", "Call was already ended.")
        conn.execute(text("UPDATE calls SET ended_at = :t, outcome = :o, notes = :n WHERE call_id = :c"),
                     {"t": fmt_ts(now), "o": outcome, "n": notes, "c": call_id})
        return Result(True, "CALL_ENDED", "Call ended.", {"call_id": call_id, "retailer_id": row[0],
                                                          "outcome": outcome, "ended_at": fmt_ts(now), "notes": notes})


def schedule_callback(retailer_id: str, requested_for: datetime, reason: str | None = None,
                      call_id: int | None = None, engine: Engine | None = None,
                      now: datetime | None = None, kind: str = CALLBACK_KIND_REQUESTED) -> Result:
    """Create a PENDING callback task (retailer-requested by default). Refused for DNC retailers."""
    now = now or utc_now()
    if not isinstance(requested_for, datetime):
        return Result(False, "INVALID_TIME", "requested_for must be a datetime.")
    with write_transaction(engine or default_engine()) as conn:
        bad = _guard(conn, retailer_id, call_id)
        if bad:
            return bad
        if is_do_not_call(conn, retailer_id):
            return Result(False, "DO_NOT_CALL", "Cannot schedule a callback for a do-not-call retailer.")
        cur = conn.execute(text(
            "INSERT INTO callbacks (retailer_id, call_id, requested_for, reason, status, created_at, kind) "
            "VALUES (:r, :c, :f, :why, 'PENDING', :t, :k)"),
            {"r": retailer_id, "c": call_id, "f": fmt_ts(requested_for), "why": reason, "t": fmt_ts(now),
             "k": kind})
        return Result(True, "CALLBACK_SCHEDULED", "Callback scheduled.", {
            "callback_id": cur.lastrowid, "retailer_id": retailer_id, "call_id": call_id,
            "requested_for": fmt_ts(requested_for), "reason": reason, "status": "PENDING", "kind": kind})


def escalate_to_human(retailer_id: str, reason: str, source: str = "HUMAN_REQUEST", call_id: int | None = None,
                      complaint_id: int | None = None, engine: Engine | None = None,
                      now: datetime | None = None) -> Result:
    """Create an OPEN escalation for a human sales representative."""
    now = now or utc_now()
    if not (isinstance(reason, str) and reason.strip()):
        return Result(False, "REASON_REQUIRED", "An escalation needs a reason.")
    from config.business_rules import ESCALATION_SOURCES
    if source not in ESCALATION_SOURCES:
        return Result(False, "INVALID_SOURCE", f"source must be one of {list(ESCALATION_SOURCES)}.")
    with write_transaction(engine or default_engine()) as conn:
        bad = _guard(conn, retailer_id, call_id)
        if bad:
            return bad
        cur = conn.execute(text(
            "INSERT INTO escalations (retailer_id, call_id, complaint_id, source, reason, status, created_at) "
            "VALUES (:r, :c, :cp, :s, :why, 'OPEN', :t)"),
            {"r": retailer_id, "c": call_id, "cp": complaint_id, "s": source, "why": reason.strip(), "t": fmt_ts(now)})
        return Result(True, "ESCALATED", "Escalated to a human representative.", {
            "escalation_id": cur.lastrowid, "retailer_id": retailer_id, "source": source,
            "reason": reason.strip(), "status": "OPEN"})


def log_complaint(retailer_id: str, description: str, category: str = "OTHER", call_id: int | None = None,
                  escalate: bool = True, engine: Engine | None = None, now: datetime | None = None) -> Result:
    """Record a complaint and (by default) open a linked escalation so a human follows up."""
    now = now or utc_now()
    if not (isinstance(description, str) and description.strip()):
        return Result(False, "DESCRIPTION_REQUIRED", "A complaint needs a description.")
    if category not in COMPLAINT_CATEGORIES:
        return Result(False, "INVALID_CATEGORY", f"category must be one of {list(COMPLAINT_CATEGORIES)}.")
    with write_transaction(engine or default_engine()) as conn:
        bad = _guard(conn, retailer_id, call_id)
        if bad:
            return bad
        cur = conn.execute(text(
            "INSERT INTO complaints (retailer_id, call_id, category, description, status, created_at) "
            "VALUES (:r, :c, :cat, :d, 'OPEN', :t)"),
            {"r": retailer_id, "c": call_id, "cat": category, "d": description.strip(), "t": fmt_ts(now)})
        complaint_id = cur.lastrowid
        data: dict[str, Any] = {"complaint_id": complaint_id, "retailer_id": retailer_id, "category": category,
                                "description": description.strip(), "status": "OPEN", "escalation_id": None}
        if escalate:
            e = conn.execute(text(
                "INSERT INTO escalations (retailer_id, call_id, complaint_id, source, reason, status, created_at) "
                "VALUES (:r, :c, :cp, 'COMPLAINT', :why, 'OPEN', :t)"),
                {"r": retailer_id, "c": call_id, "cp": complaint_id, "why": description.strip(), "t": fmt_ts(now)})
            data["escalation_id"] = e.lastrowid
        return Result(True, "COMPLAINT_LOGGED", "Complaint recorded.", data)


def set_do_not_call(retailer_id: str, reason: str | None = None, call_id: int | None = None,
                    engine: Engine | None = None, now: datetime | None = None) -> Result:
    """Record a do-not-call request and cancel the retailer's pending callbacks.

    Stored in ``dnc_registry`` (not in the imported preferences table) so that re-importing the
    workbook can never erase a retailer's opt-out. Idempotent.
    """
    now = now or utc_now()
    with write_transaction(engine or default_engine()) as conn:
        bad = _guard(conn, retailer_id, call_id)
        if bad:
            return bad
        conn.execute(text(
            "INSERT INTO dnc_registry (retailer_id, reason, call_id, recorded_at) VALUES (:r, :why, :c, :t) "
            "ON CONFLICT(retailer_id) DO NOTHING"),
            {"r": retailer_id, "why": reason, "c": call_id, "t": fmt_ts(now)})
        cancelled = conn.execute(text(
            "UPDATE callbacks SET status = 'CANCELLED' WHERE retailer_id = :r AND status = 'PENDING'"),
            {"r": retailer_id}).rowcount
        return Result(True, "DNC_RECORDED", "Do-not-call recorded.", {
            "retailer_id": retailer_id, "reason": reason, "callbacks_cancelled": cancelled})


def log_market_insight(retailer_id: str, text_: str, insight_type: str = "GENERAL", call_id: int | None = None,
                       engine: Engine | None = None, now: datetime | None = None) -> Result:
    """Store a market insight (e.g. a competitor promotion) without creating any order."""
    now = now or utc_now()
    if not (isinstance(text_, str) and text_.strip()):
        return Result(False, "TEXT_REQUIRED", "An insight needs text.")
    with write_transaction(engine or default_engine()) as conn:
        bad = _guard(conn, retailer_id, call_id)
        if bad:
            return bad
        cur = conn.execute(text(
            "INSERT INTO market_insights (retailer_id, call_id, insight_type, text, created_at) "
            "VALUES (:r, :c, :ty, :x, :t)"),
            {"r": retailer_id, "c": call_id, "ty": insight_type, "x": text_.strip(), "t": fmt_ts(now)})
        return Result(True, "INSIGHT_LOGGED", "Insight recorded.", {
            "insight_id": cur.lastrowid, "retailer_id": retailer_id, "insight_type": insight_type,
            "text": text_.strip()})


def resolve_escalation(escalation_id: int, engine: Engine | None = None) -> Result:
    """Close an escalation (and resolve its linked complaint) once a human has dealt with it."""
    with write_transaction(engine or default_engine()) as conn:
        row = conn.execute(text("SELECT complaint_id, status FROM escalations WHERE escalation_id = :e"),
                           {"e": escalation_id}).first()
        if row is None:
            return Result(False, "UNKNOWN_ESCALATION", "Escalation not found.")
        conn.execute(text("UPDATE escalations SET status = 'CLOSED' WHERE escalation_id = :e"), {"e": escalation_id})
        if row[0] is not None:
            conn.execute(text("UPDATE complaints SET status = 'RESOLVED' WHERE complaint_id = :c"), {"c": row[0]})
        return Result(True, "ESCALATION_RESOLVED", "Escalation closed.", {"escalation_id": escalation_id})


def record_busy(call_id: int, callback_time: datetime, reason: str | None = None,
                engine: Engine | None = None, now: datetime | None = None) -> Result:
    """Retailer is busy: schedule the callback they asked for and NEVER push an order.

    One transaction: creates the retailer-requested callback, cancels any open cart of this call
    (nothing is left to be confirmed), and ends the call as CALLBACK_SCHEDULED. A callback time is
    required; the engine does not invent one.
    """
    now = now or utc_now()
    if not isinstance(callback_time, datetime):
        return Result(False, "CALLBACK_TIME_REQUIRED", "Ask the retailer when to call back; no time was given.")
    with write_transaction(engine or default_engine()) as conn:
        call = conn.execute(text("SELECT retailer_id, ended_at FROM calls WHERE call_id = :c"), {"c": call_id}).first()
        if call is None:
            return Result(False, "UNKNOWN_CALL", "Call not found.")
        if call[1] is not None:
            return Result(False, "CALL_ALREADY_ENDED", "Call was already ended.")
        retailer_id = call[0]
        if is_do_not_call(conn, retailer_id):
            return Result(False, "DO_NOT_CALL", "Retailer is on the do-not-call list.")
        cb = conn.execute(text(
            "INSERT INTO callbacks (retailer_id, call_id, requested_for, reason, status, created_at, kind) "
            "VALUES (:r, :c, :f, :why, 'PENDING', :t, :k)"),
            {"r": retailer_id, "c": call_id, "f": fmt_ts(callback_time), "why": reason or "retailer busy",
             "t": fmt_ts(now), "k": CALLBACK_KIND_REQUESTED})
        carts = conn.execute(text(
            "UPDATE carts SET status = :x, updated_at = :t WHERE call_id = :c AND status = :o"),
            {"x": CART_CANCELLED, "t": fmt_ts(now), "c": call_id, "o": CART_OPEN}).rowcount
        conn.execute(text("UPDATE calls SET ended_at = :t, outcome = 'CALLBACK_SCHEDULED', notes = :n WHERE call_id = :c"),
                     {"t": fmt_ts(now), "n": "busy", "c": call_id})
        return Result(True, "BUSY_CALLBACK_SCHEDULED", "Callback scheduled; no order was pushed.", {
            "callback_id": cb.lastrowid, "retailer_id": retailer_id, "requested_for": fmt_ts(callback_time),
            "open_carts_cancelled": carts, "order_pushed": False})


def _window_contains(window: str | None, moment: datetime) -> bool:
    try:
        a, b = (datetime.strptime(x.strip(), "%H:%M").time() for x in window.split("-"))  # type: ignore[union-attr]
    except (ValueError, AttributeError):
        return False
    return a <= moment.time() < b


def record_no_answer(call_id: int, engine: Engine | None = None, now: datetime | None = None) -> Result:
    """Retailer did not answer: end the call as NOT_REACHED and schedule a retry if allowed.

    Up to NO_ANSWER_MAX_RETRIES retries, NO_ANSWER_RETRY_GAP_HOURS apart, each inside the preferred
    calling window. A retry that would fall outside the window is NOT scheduled (no rolling over to
    another day). Retries are system tasks: no scheduling priority, but exempt from the cooldown.
    """
    now = now or utc_now()
    with write_transaction(engine or default_engine()) as conn:
        call = conn.execute(text("SELECT retailer_id, ended_at FROM calls WHERE call_id = :c"), {"c": call_id}).first()
        if call is None:
            return Result(False, "UNKNOWN_CALL", "Call not found.")
        if call[1] is not None:
            return Result(False, "CALL_ALREADY_ENDED", "Call was already ended.")
        retailer_id = call[0]
        conn.execute(text("UPDATE calls SET ended_at = :t, outcome = 'NOT_REACHED' WHERE call_id = :c"),
                     {"t": fmt_ts(now), "c": call_id})
        # consecutive unanswered attempts, newest first, up to the first answered call
        attempts = 0
        for (outcome,) in conn.execute(text(
                "SELECT outcome FROM calls WHERE retailer_id = :r AND ended_at IS NOT NULL ORDER BY call_id DESC"),
                {"r": retailer_id}):
            if outcome != "NOT_REACHED":
                break
            attempts += 1
        if is_do_not_call(conn, retailer_id):
            return Result(False, "DO_NOT_CALL", "Retailer is on the do-not-call list; no retry.", {"attempts": attempts})
        if attempts > NO_ANSWER_MAX_RETRIES:
            return Result(False, "RETRIES_EXHAUSTED", "Maximum retries reached.", {"attempts": attempts})
        retry_at = now + timedelta(hours=NO_ANSWER_RETRY_GAP_HOURS)
        window = conn.execute(text("SELECT Preferred_Calling_Window FROM retailer_preferences WHERE Retailer_ID = :r"),
                              {"r": retailer_id}).scalar()
        if not _window_contains(window, retry_at):
            return Result(False, "NO_RETRY_WINDOW", "The retry time falls outside the preferred calling window.",
                          {"attempts": attempts, "would_retry_at": fmt_ts(retry_at), "window": window})
        cb = conn.execute(text(
            "INSERT INTO callbacks (retailer_id, call_id, requested_for, reason, status, created_at, kind) "
            "VALUES (:r, :c, :f, 'no answer retry', 'PENDING', :t, :k)"),
            {"r": retailer_id, "c": call_id, "f": fmt_ts(retry_at), "t": fmt_ts(now), "k": CALLBACK_KIND_RETRY})
        return Result(True, "RETRY_SCHEDULED", "Retry scheduled.", {
            "callback_id": cb.lastrowid, "retailer_id": retailer_id, "retry_number": attempts,
            "retry_at": fmt_ts(retry_at), "attempts": attempts})


CONFIRMED_CANCELLATION_REASON = "CONFIRMED_ORDER_CANCELLATION"


def request_confirmed_order_cancellation(retailer_id: str, order_id: str, request_text: str,
                                         call_id: int | None = None, engine: Engine | None = None,
                                         now: datetime | None = None) -> Result:
    """Record that a retailer asked to cancel an already CONFIRMED order, for a human to handle.

    This does NOT cancel the order, release stock, or touch any order/reservation row. It creates one
    OPEN escalation whose reason starts with ``CONFIRMED_ORDER_CANCELLATION | order=<id> |`` and contains
    the retailer's request. The order must exist and belong to the retailer. Check-and-insert happens in one
    write transaction, so repeated or concurrent requests for the same order yield a single escalation
    (later calls return ``ALREADY_ESCALATED`` with the existing escalation id).
    """
    now = now or utc_now()
    with write_transaction(engine or default_engine()) as conn:
        bad = _guard(conn, retailer_id, call_id)
        if bad:
            return bad
        order = conn.execute(text("SELECT retailer_id FROM orders WHERE order_id = :o"), {"o": order_id}).first() \
            if isinstance(order_id, str) else None
        if order is None or order[0] != retailer_id:
            return Result(False, "ORDER_NOT_FOUND", "No such confirmed order for this retailer.")
        prefix = f"{CONFIRMED_CANCELLATION_REASON} | order={order_id} |"
        existing = conn.execute(text(
            "SELECT escalation_id FROM escalations WHERE retailer_id = :r AND substr(reason, 1, :n) = :p "
            "ORDER BY escalation_id LIMIT 1"), {"r": retailer_id, "n": len(prefix), "p": prefix}).first()
        if existing:
            return Result(True, "ALREADY_ESCALATED", "A representative has already been asked to handle this cancellation.",
                          {"escalation_id": existing[0], "order_id": order_id, "duplicate": True})
        summary = f"{prefix} retailer_request: {' '.join((request_text or '').split())[:200]}"
        cur = conn.execute(text(
            "INSERT INTO escalations (retailer_id, call_id, complaint_id, source, reason, status, created_at) "
            "VALUES (:r, :c, NULL, 'OTHER', :why, 'OPEN', :t)"),
            {"r": retailer_id, "c": call_id, "why": summary, "t": fmt_ts(now)})
        return Result(True, "ESCALATED", "Cancellation request escalated; the order itself is unchanged.", {
            "escalation_id": cur.lastrowid, "order_id": order_id, "reason": summary, "duplicate": False,
            "order_cancelled": False})
