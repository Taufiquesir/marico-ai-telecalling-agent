"""Audit log for conversations: in-memory per session, the standard logger, and the agent_events table.

Retailer text is redacted before it is stored (secrets, long digit runs, e-mails). API keys are never
passed to this module.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, text

from agent.safety import redact
from engine.clock import fmt_ts, utc_now

logger = logging.getLogger("marico.agent")

EVENT_TYPES = ("session_started", "retailer_message", "agent_response", "state_transition", "tool_call",
               "tool_result", "order_change", "language_switch", "safety", "error", "session_closed")

DDL = """CREATE TABLE IF NOT EXISTS agent_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
)"""


def ensure_event_table(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql(DDL)
        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_agent_events_session ON agent_events(session_id, seq)")


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value


class EventLog:
    """Records events; the DB write is best-effort so logging can never break a call."""

    def __init__(self, engine: Engine | None = None, clock=utc_now) -> None:
        self.engine = engine
        self.clock = clock
        self._seq: dict[str, int] = {}

    def record(self, session_id: str, event_type: str, payload: dict[str, Any], sink: list[dict[str, Any]]) -> None:
        seq = self._seq.get(session_id, 0) + 1
        self._seq[session_id] = seq
        stamp: datetime = self.clock()
        event = {"seq": seq, "ts": fmt_ts(stamp), "type": event_type, "data": _clean(payload)}
        sink.append(event)
        level = logging.ERROR if event_type == "error" else logging.INFO
        logger.log(level, "%s %s %s", session_id, event_type, json.dumps(event["data"], ensure_ascii=False, default=str)[:500])
        if self.engine is not None:
            try:
                with self.engine.begin() as conn:
                    conn.execute(text("INSERT INTO agent_events (session_id, seq, event_type, created_at, payload_json) "
                                      "VALUES (:s, :q, :t, :c, :p)"),
                                 {"s": session_id, "q": seq, "t": event_type, "c": event["ts"],
                                  "p": json.dumps(event["data"], ensure_ascii=False, default=str)})
            except Exception:  # noqa: BLE001 - logging must never break the call
                logger.exception("could not persist agent event")
