"""Per-call conversation session. Everything the agent needs to remember lives here, in Python."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

from agent.event_log import EventLog
from agent.safety import ConsentSignal
from agent.state_machine import State, StateMachine
from config.settings import AGENT_IDENTITY_MAX_ATTEMPTS


@dataclass
class Session:
    """One phone call. Sessions never share state: each has its own cart, history, lock and event list."""

    session_id: str
    retailer_id: str
    call_id: int
    distributor_id: str
    log_sink: EventLog
    language: str = "hinglish"
    preferred_language: str = "hinglish"
    script: str = "latin"
    machine: StateMachine = field(default_factory=StateMachine)
    verified: bool = False
    identity_attempts: int = 0
    cart_id: int | None = None
    order_id: str | None = None
    cancel_escalation_id: int | None = None   # escalation raised for a cancel request on the confirmed order
    messages: list[dict[str, Any]] = field(default_factory=list)        # Anthropic-format history
    retailer_messages: list[str] = field(default_factory=list)           # sanitised retailer speech
    tool_history: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    consent: ConsentSignal | None = None                                 # valid for the current turn only
    turn: int = 0
    known_skus: set[str] = field(default_factory=set)                   # SKUs returned by search/recommend
    suggested_qty: dict[str, int] = field(default_factory=dict)         # quantities we proposed (from recommend)
    cross_sell_available: bool = False
    cross_sell_offered: bool = False
    grounded_amounts: set[float] = field(default_factory=set)
    grounded_order_ids: set[str] = field(default_factory=set)
    executed: dict[str, dict[str, Any]] = field(default_factory=dict)   # tool_use_id -> outcome (idempotency)
    turn_side_effects: dict[str, dict[str, Any]] = field(default_factory=dict)
    pending_unsupported_offer: bool = False
    degraded: bool = False
    closed: bool = False
    call_ended: bool = False
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    @property
    def identity_locked(self) -> bool:
        """True once the allowed number of failed name checks is used up (no more guessing; offer a human / callback)."""
        return not self.verified and self.identity_attempts >= AGENT_IDENTITY_MAX_ATTEMPTS

    @property
    def state(self) -> State:
        return self.machine.state

    def log(self, event_type: str, **payload: Any) -> None:
        self.log_sink.record(self.session_id, event_type, payload, self.events)

    def signal(self, name: str, **info: Any) -> State:
        """Apply a state-machine signal and log the transition (if any)."""
        before = self.machine.state
        after = self.machine.apply_signal(name, **info)
        if after != before:
            self.log("state_transition", **{"from": before.value, "to": after.value, "signal": name})
            if name == "CART_MODIFIED" and before in (State.READ_BACK, State.EXPLICIT_CONFIRMATION):
                self.log("order_change", change="confirmation_reset", cart_id=self.cart_id)
        return after
