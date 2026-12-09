"""Read-only views for the dashboard, plus persistence of final call outcomes.

Nothing here changes business state except the ``call_summaries`` row written once per call. All business
rules stay in engine/ and agent/ (this layer only reads and presents).
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, text

from agent.safety import redact
from engine import order_manager
from engine.clock import fmt_ts
from engine.db import connection_scope, write_transaction
from engine.retailer_service import is_do_not_call

SUMMARY_DDL = """CREATE TABLE IF NOT EXISTS call_summaries (
    call_id INTEGER PRIMARY KEY REFERENCES calls(call_id),
    session_id TEXT NOT NULL UNIQUE,
    retailer_id TEXT NOT NULL,
    outcome TEXT,
    order_id TEXT,
    language TEXT,
    final_state TEXT,
    ended_reason TEXT,
    transcript_json TEXT NOT NULL,
    order_json TEXT,
    created_at TEXT NOT NULL
)"""


def ensure_summary_table(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql(SUMMARY_DDL)


def list_retailers(engine: Engine) -> list[dict[str, Any]]:
    with connection_scope(engine, None) as conn:
        rows = conn.execute(text(
            "SELECT Retailer_ID, Retailer_Name, City, State, Preferred_Language, Distributor_ID, Outlet_Type "
            "FROM retailer_master ORDER BY Retailer_ID")).all()
        return [{"retailer_id": r[0], "name": r[1], "city": r[2], "state": r[3], "preferred_language": r[4],
                 "distributor_id": r[5], "outlet_type": r[6], "do_not_call": is_do_not_call(conn, r[0])} for r in rows]


def retailer_exists(engine: Engine, retailer_id: str) -> bool:
    with connection_scope(engine, None) as conn:
        return conn.execute(text("SELECT 1 FROM retailer_master WHERE Retailer_ID = :r"), {"r": retailer_id}).first() is not None


def cart_view(engine: Engine, cart_id: int | None, distributor_id: str, now: datetime) -> dict[str, Any]:
    """Current cart with stock position. Read-only: does NOT mark the cart as read back."""
    empty = {"cart_id": cart_id, "status": None, "lines": [], "total_units": 0, "order_value_inr": 0.0}
    if cart_id is None:
        return empty
    with connection_scope(engine, None) as conn:
        status = conn.execute(text("SELECT status FROM carts WHERE cart_id = :c"), {"c": cart_id}).scalar()
        if status is None:
            return empty
        lines = order_manager.build_lines(conn, cart_id, distributor_id, now)
    for l in lines:
        l["stock_ok"] = l["quantity_units"] <= l["available_units"]
    return {"cart_id": cart_id, "status": status, "lines": lines, "total_units": sum(l["quantity_units"] for l in lines),
            "order_value_inr": round(sum(l["line_value_inr"] for l in lines), 2)}


def operations_view(engine: Engine, db_call_id: int) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    with connection_scope(engine, None) as conn:
        for key, table in (("callbacks", "callbacks"), ("complaints", "complaints"), ("escalations", "escalations")):
            rows = conn.execute(text(f"SELECT * FROM {table} WHERE call_id = :c ORDER BY 1"), {"c": db_call_id}).mappings().all()
            out[key] = [dict(r) for r in rows]
    return out


def order_for_call(engine: Engine, db_call_id: int) -> dict[str, Any] | None:
    """The confirmed order created during this call (structured JSON written by the engine), if any."""
    with connection_scope(engine, None) as conn:
        row = conn.execute(text(
            "SELECT o.order_json FROM orders o JOIN carts c ON c.cart_id = o.cart_id WHERE c.call_id = :c"),
            {"c": db_call_id}).first()
    return json.loads(row[0]) if row else None


def call_row(engine: Engine, db_call_id: int) -> dict[str, Any] | None:
    with connection_scope(engine, None) as conn:
        r = conn.execute(text("SELECT call_id, retailer_id, started_at, ended_at, outcome, notes FROM calls WHERE call_id = :c"),
                         {"c": db_call_id}).mappings().first()
    return dict(r) if r else None


def save_summary(engine: Engine, *, db_call_id: int, session_id: str, retailer_id: str, language: str, final_state: str,
                 ended_reason: str, transcript: list[dict[str, Any]], order: dict[str, Any] | None, now: datetime) -> bool:
    """Persist the final structured outcome once. Returns False if a summary already existed (duplicate-safe)."""
    call = call_row(engine, db_call_id) or {}
    safe_transcript = [{**t, "text": redact(t["text"])} for t in transcript]
    with write_transaction(engine) as conn:
        res = conn.execute(text(
            "INSERT OR IGNORE INTO call_summaries (call_id, session_id, retailer_id, outcome, order_id, language, final_state, "
            "ended_reason, transcript_json, order_json, created_at) VALUES (:c, :s, :r, :o, :oid, :l, :f, :e, :t, :oj, :ts)"),
            {"c": db_call_id, "s": session_id, "r": retailer_id, "o": call.get("outcome"), "oid": (order or {}).get("order_id"),
             "l": language, "f": final_state, "e": ended_reason, "t": json.dumps(safe_transcript, ensure_ascii=False),
             "oj": json.dumps(order, ensure_ascii=False) if order else None, "ts": fmt_ts(now)})
        return res.rowcount == 1
