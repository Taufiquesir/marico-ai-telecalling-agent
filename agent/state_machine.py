"""Conversation state machine. State lives in Python, never in the LLM.

Main path:  GREETING -> IDENTITY_VERIFICATION -> PERMISSION -> NEEDS_AND_STOCK -> BUILD_ORDER
            -> CROSS_SELL -> READ_BACK -> EXPLICIT_CONFIRMATION -> CLOSE
Side exits: CALLBACK, ESCALATION, DNC, WRONG_PERSON, NO_ORDER (all lead to CLOSE).

Every change goes through :meth:`StateMachine.transition`, which rejects illegal moves. The LLM can
never set the state: it can only call tools, and the tool executor turns *verified outcomes* into signals.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class State(str, Enum):
    GREETING = "GREETING"
    IDENTITY_VERIFICATION = "IDENTITY_VERIFICATION"
    PERMISSION = "PERMISSION"
    NEEDS_AND_STOCK = "NEEDS_AND_STOCK"
    BUILD_ORDER = "BUILD_ORDER"
    CROSS_SELL = "CROSS_SELL"
    READ_BACK = "READ_BACK"
    EXPLICIT_CONFIRMATION = "EXPLICIT_CONFIRMATION"
    CLOSE = "CLOSE"
    CALLBACK = "CALLBACK"
    ESCALATION = "ESCALATION"
    DNC = "DNC"
    WRONG_PERSON = "WRONG_PERSON"
    NO_ORDER = "NO_ORDER"


S = State
SIDE_EXITS: frozenset[State] = frozenset({S.CALLBACK, S.ESCALATION, S.DNC, S.WRONG_PERSON, S.NO_ORDER})
MAIN_STATES: frozenset[State] = frozenset({
    S.GREETING, S.IDENTITY_VERIFICATION, S.PERMISSION, S.NEEDS_AND_STOCK, S.BUILD_ORDER, S.CROSS_SELL,
    S.READ_BACK, S.EXPLICIT_CONFIRMATION})
ORDER_STATES: frozenset[State] = frozenset({S.NEEDS_AND_STOCK, S.BUILD_ORDER, S.CROSS_SELL, S.READ_BACK,
                                            S.EXPLICIT_CONFIRMATION})

# Legal transitions. Side exits are reachable from every main state (added below).
_MAIN_TRANSITIONS: dict[State, set[State]] = {
    S.GREETING: {S.IDENTITY_VERIFICATION},
    S.IDENTITY_VERIFICATION: {S.PERMISSION},
    S.PERMISSION: {S.NEEDS_AND_STOCK},
    S.NEEDS_AND_STOCK: {S.BUILD_ORDER},
    S.BUILD_ORDER: {S.CROSS_SELL, S.READ_BACK},
    S.CROSS_SELL: {S.BUILD_ORDER, S.READ_BACK},
    S.READ_BACK: {S.BUILD_ORDER, S.EXPLICIT_CONFIRMATION},
    S.EXPLICIT_CONFIRMATION: {S.BUILD_ORDER, S.READ_BACK, S.CLOSE},
}
TRANSITIONS: dict[State, frozenset[State]] = {
    **{s: frozenset(t | SIDE_EXITS) for s, t in _MAIN_TRANSITIONS.items()},
    **{s: frozenset({S.CLOSE, S.DNC}) for s in SIDE_EXITS},   # DNC can always be added; everything else ends the call
    S.DNC: frozenset({S.CLOSE}),
    S.CLOSE: frozenset(),
}
# A side exit may also be entered from another side exit only toward DNC (handled above).


class InvalidTransition(Exception):
    """Raised when code tries to make an illegal state change."""


@dataclass
class StateMachine:
    """Holds the current state plus an audit trail of every transition."""

    state: State = S.GREETING
    trail: list[dict[str, str]] = field(default_factory=list)

    def can_transition(self, target: State) -> bool:
        return target in TRANSITIONS[self.state]

    def transition(self, target: State, reason: str) -> State:
        if target == self.state:
            return self.state
        if not self.can_transition(target):
            raise InvalidTransition(f"{self.state.value} -> {target.value} is not allowed ({reason})")
        self.trail.append({"from": self.state.value, "to": target.value, "reason": reason})
        self.state = target
        return self.state

    # ------------------------------------------------------------------ signals
    def apply_signal(self, signal: str, **info: object) -> State:
        """Translate a verified event (from Python, never from the LLM's say-so) into a transition.

        Unknown or not-applicable signals leave the state unchanged. Returns the resulting state.
        """
        st = self.state
        if st == S.CLOSE:
            return st
        try:
            if signal == "GREETING_DELIVERED" and st == S.GREETING:
                self.transition(S.IDENTITY_VERIFICATION, signal)
            elif signal == "IDENTITY_VERIFIED" and st in (S.GREETING, S.IDENTITY_VERIFICATION):
                if st == S.GREETING:
                    self.transition(S.IDENTITY_VERIFICATION, "greeting skipped by verification")
                self.transition(S.PERMISSION, signal)
            elif signal == "IDENTITY_FAILED_FINAL" and st in (S.GREETING, S.IDENTITY_VERIFICATION, S.PERMISSION):
                self.transition(S.WRONG_PERSON, signal)
            elif signal == "WRONG_PERSON_REPORTED" and st in (S.GREETING, S.IDENTITY_VERIFICATION, S.PERMISSION):
                self.transition(S.WRONG_PERSON, signal)
            elif signal == "PERMISSION_GRANTED" and st == S.PERMISSION:
                self.transition(S.NEEDS_AND_STOCK, signal)
            elif signal == "CART_MODIFIED":
                if st in (S.NEEDS_AND_STOCK, S.CROSS_SELL, S.READ_BACK, S.EXPLICIT_CONFIRMATION):
                    self.transition(S.BUILD_ORDER, "cart modified: confirmation reset")
            elif signal == "CROSS_SELL_OFFERED" and st == S.BUILD_ORDER:
                self.transition(S.CROSS_SELL, signal)
            elif signal == "CROSS_SELL_DECLINED" and st == S.CROSS_SELL:
                self.transition(S.BUILD_ORDER, signal)
            elif signal == "READ_BACK_DONE" and st in (S.BUILD_ORDER, S.CROSS_SELL, S.EXPLICIT_CONFIRMATION):
                self.transition(S.READ_BACK, signal)
            elif signal == "TURN_COMPLETED":
                if st == S.GREETING:
                    self.transition(S.IDENTITY_VERIFICATION, "greeting delivered")
                elif st == S.READ_BACK:
                    self.transition(S.EXPLICIT_CONFIRMATION, "agent asked for explicit confirmation")
            elif signal == "ORDER_CONFIRMED" and st == S.EXPLICIT_CONFIRMATION:
                self.transition(S.CLOSE, signal)
            elif signal in ("ORDER_CANCELLED", "NOT_INTERESTED"):
                if st in MAIN_STATES:
                    self.transition(S.NO_ORDER, signal)
            elif signal == "CALLBACK_SCHEDULED" and st in MAIN_STATES:
                self.transition(S.CALLBACK, signal)
            elif signal == "ESCALATED" and st in MAIN_STATES:
                self.transition(S.ESCALATION, signal)
            elif signal == "DNC_RECORDED" and st != S.DNC:
                self.transition(S.DNC, signal)
            elif signal == "CALL_ENDED":
                if st in MAIN_STATES:  # ended without a confirmed order (confirmed orders are already CLOSE)
                    self.transition(S.NO_ORDER, "call ended before an order was confirmed")
                self.transition(S.CLOSE, signal)
        except InvalidTransition:
            pass  # not applicable in this state; state unchanged
        return self.state
