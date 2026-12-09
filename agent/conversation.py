"""Conversation manager: one Session per call, isolated by session id.

Public API (as specified): start_conversation, process_retailer_message, process_tool_calls,
generate_response, end_conversation. The model only produces words and tool requests; every decision that
matters (state, identity, consent, stock, cart) is made in Python by the state machine, the tool
executor and the Phase 1 engine.
"""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Engine, text

from agent import event_log as elog
from agent import language as lang
from agent import prompts
from agent.llm_client import LLMBackend, LLMError, LLMResponse
from agent.safety import (EXPLICIT_YES, classify_confirmation, detect_dnc, grounding_violations, redact,
                          sanitize_retailer_text)
from agent.session import Session
from agent.state_machine import SIDE_EXITS, State
from agent.tool_executor import ToolExecutor
from agent.tools import tool_definitions
from config.settings import AGENT_MAX_TOOL_ITERATIONS
from engine import operations, retailer_service
from engine.clock import utc_now

S = State
_NO_SPEECH = "(no speech detected)"
_REPAIR = {lang.HI: "Maaf kijiye ji, kya aap dobara bata sakte hain?", lang.EN: "Sorry, could you please say that again?",
           lang.HINGLISH: "Sorry ji, kya aap dobara bata sakte hain?"}
_CONSENT_NOTES = {
    "EXPLICIT_YES": "EXPLICIT YES - the retailer clearly agreed; you may call confirm_order now.",
    "AMBIGUOUS": "AMBIGUOUS (e.g. 'theek hai', 'hmm', a question) - this is NOT a confirmation. Ask a clear yes/no; do not call confirm_order.",
    "HOLD": "The retailer asked you to WAIT. Do not confirm; wait politely.",
    "NO": "The retailer said NO. Do not confirm; ask what they want to change or cancel.",
    "CANCEL": "The retailer wants to CANCEL. Do not confirm; use cancel_order after a brief acknowledgement.",
    "CHANGE": "The retailer wants to CHANGE the order. Update it with the tools, then read the summary back again.",
    "OTHER": "Not a confirmation. Ask a clear yes/no question; do not call confirm_order.",
}
_OUTCOME_FOR_STATE = {S.CALLBACK: "CALLBACK_SCHEDULED", S.ESCALATION: "ESCALATED", S.DNC: "DO_NOT_CALL",
                      S.WRONG_PERSON: "WRONG_PERSON", S.NO_ORDER: "NO_ORDER", S.CLOSE: "OTHER"}


@dataclass
class TurnResult:
    reply: str
    state: str
    language: str
    closed: bool
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    degraded: bool = False


class ConversationManager:
    def __init__(self, engine: Engine, llm: LLMBackend, clock=utc_now) -> None:
        self.engine, self.llm, self.clock = engine, llm, clock
        elog.ensure_event_table(engine)
        self.log = elog.EventLog(engine, clock)
        self.executor = ToolExecutor(engine, clock)
        self.sessions: dict[str, Session] = {}
        self._guard = threading.Lock()
        self._tools = tool_definitions()

    # ------------------------------------------------------------------ lifecycle
    def start_conversation(self, retailer_id: str, session_id: str | None = None) -> dict[str, Any]:
        """Open the call record, create an isolated session and produce the greeting."""
        started = operations.start_call(retailer_id, self.engine, self.clock())
        if not started.ok:
            return {"ok": False, "code": started.code, "message": started.message}
        ctx = retailer_service.get_retailer_context(retailer_id, None, self.engine)   # unverified view only
        with self.engine.connect() as conn:
            distributor = conn.execute(text("SELECT Distributor_ID FROM retailer_master WHERE Retailer_ID = :r"),
                                       {"r": retailer_id}).scalar_one()
        sid = session_id or uuid.uuid4().hex
        with self._guard:
            if sid in self.sessions:
                operations.end_call(started.data["call_id"], "OTHER", "duplicate session id", self.engine, self.clock())
                return {"ok": False, "code": "SESSION_EXISTS", "message": "That session id is already in use."}
            s = Session(sid, retailer_id, started.data["call_id"], distributor, self.log,
                        language=lang.language_from_preference(ctx.preferred_language))
            s.preferred_language = s.language
            self.sessions[sid] = s
        s.log("session_started", retailer_id=retailer_id, call_id=s.call_id, language=s.language)
        with s.lock:
            event = "[system event: the call has just connected. Greet the retailer now.]"
            s.messages.append({"role": "user", "content": event})
            try:
                resp = self._run_model_loop(s, None)
            except LLMError as exc:
                return self._degrade(s, exc, greeting=True)
            s.signal("TURN_COMPLETED")
            s.log("agent_response", text=resp.text)
        return {"ok": True, "session_id": sid, "call_id": s.call_id, "reply": resp.text, "state": s.state.value,
                "language": s.language}

    def get_session(self, session_id: str) -> Session:
        try:
            return self.sessions[session_id]
        except KeyError:
            raise KeyError("unknown session") from None

    def end_conversation(self, session_id: str, outcome: str = "OTHER", notes: str | None = None) -> dict[str, Any]:
        """Force-close a call (e.g. retailer hung up). Idempotent."""
        s = self.get_session(session_id)
        with s.lock:
            res = self.executor.finish_call(s, "ORDER_PLACED" if s.order_id else outcome, notes)
            return {"ok": res.ok, "code": res.code, "state": s.state.value, "order_id": s.order_id}

    # ------------------------------------------------------------------ one retailer turn
    def process_retailer_message(self, session_id: str, message: str) -> TurnResult:
        s = self.get_session(session_id)
        with s.lock:
            return self._turn(s, message)

    def _turn(self, s: Session, message: str) -> TurnResult:
        text_ = sanitize_retailer_text(message)
        if s.order_id and text_ and classify_confirmation(text_).kind == "CANCEL":
            return self._cancel_confirmed_order(s, text_)       # works on open or already-closed calls
        if s.closed:
            return TurnResult(lang.canned(lang.CLOSED_REPLY, s.language), s.state.value, s.language, True)
        s.turn += 1
        s.consent = None
        s.log("retailer_message", text=text_)
        mark = len(s.tool_history)
        spoken = bool(text_)
        if spoken:
            s.retailer_messages.append(text_)

        # 1. language tracking (state is untouched by a language change)
        hint = None
        det = lang.detect_language(text_, getattr(s, "preferred_language", None)) if spoken else None
        if det is not None and not det.supported:
            return self._unsupported_language(s, text_, det)
        if s.pending_unsupported_offer and spoken and classify_confirmation(text_).kind == EXPLICIT_YES:
            return self._unsupported_accept(s, text_)      # agreed to the human callback
        s.pending_unsupported_offer = False
        if det is not None and det.language and det.language != s.language:
            s.log("language_switch", **{"from": s.language, "to": det.language})
            s.language, s.script = det.language, det.script
            hint = "The retailer just switched language: continue in their language with the same order and state."
        elif det is not None and det.script in ("devanagari", "native", "latin") and det.language == s.language:
            s.script = det.script

        # 2. do-not-call: deterministic, immediate, no selling
        if spoken and detect_dnc(text_):
            return self._do_not_call(s, text_)

        # 3. consent is classified by Python, and only while a confirmation is actually pending
        consent_note = None
        if s.state == S.EXPLICIT_CONFIRMATION and spoken:
            s.consent = classify_confirmation(text_)
            consent_note = _CONSENT_NOTES.get(s.consent.kind, _CONSENT_NOTES["OTHER"])

        s.messages.append({"role": "user", "content": text_ if spoken else _NO_SPEECH})
        try:
            resp = self._run_model_loop(s, consent_note, hint)
        except LLMError as exc:
            return self._degrade(s, exc)
        reply = self._grounded(s, resp, consent_note, hint)
        s.signal("TURN_COMPLETED")
        s.log("agent_response", text=reply)
        self._auto_finish(s)
        return TurnResult(reply, s.state.value, s.language, s.closed,
                          list(s.tool_history[mark:]), False)

    # ------------------------------------------------------------------ model loop
    def generate_response(self, s: Session, consent_note: str | None = None, hint: str | None = None) -> LLMResponse:
        """One model call with the system prompt rebuilt from current session state."""
        now = self.clock()
        now_text = f"{now:%A %d %B %Y %H:%M} (ISO {now:%Y-%m-%dT%H:%M:%S})"
        system = prompts.build_system(s, now_text, consent_note, hint)
        resp = self.llm.create_message(system, s.messages, self._tools)
        s.messages.append({"role": "assistant", "content": resp.content or [{"type": "text", "text": resp.text}]})
        return resp

    def process_tool_calls(self, s: Session, resp: LLMResponse) -> list[dict[str, Any]]:
        """Run every tool the model asked for (through the policy layer) and build the tool_result blocks."""
        blocks = []
        for call in resp.tool_calls:
            out = self.executor.execute(s, call.id, call.name, call.input)
            block = {"type": "tool_result", "tool_use_id": call.id, "content": out.content}
            if out.is_error:
                block["is_error"] = True
            blocks.append(block)
        return blocks

    def _run_model_loop(self, s: Session, consent_note: str | None, hint: str | None = None) -> LLMResponse:
        for _ in range(AGENT_MAX_TOOL_ITERATIONS):
            resp = self.generate_response(s, consent_note, hint)
            if not resp.tool_calls:
                return resp
            s.messages.append({"role": "user", "content": self.process_tool_calls(s, resp)})
            if s.closed:           # a tool ended the call: let the model say goodbye once
                final = self.generate_response(s, consent_note, hint)
                if final.tool_calls:   # no more tools once closed: answer every tool_use to keep history valid
                    s.messages.append({"role": "user", "content": self.process_tool_calls(s, final)})
                    return LLMResponse(lang.canned(lang.CLOSED_REPLY, s.language), content=[])
                return final
        raise LLMError("other", "tool loop did not converge")

    def _grounded(self, s: Session, resp: LLMResponse, consent_note: str | None, hint: str | None) -> str:
        bad = grounding_violations(resp.text, s.grounded_amounts, s.grounded_order_ids)
        if not bad:
            return resp.text
        s.log("safety", kind="ungrounded_reply", violations=bad)
        s.messages.append({"role": "user", "content": "[system: your last reply contained values no tool returned: "
                           f"{', '.join(bad)}. Rewrite it using only tool-provided amounts and order ids.]"})
        try:
            retry = self.generate_response(s, consent_note, hint)
            if not retry.tool_calls and not grounding_violations(retry.text, s.grounded_amounts, s.grounded_order_ids):
                return retry.text
            if retry.tool_calls:
                s.messages.append({"role": "user", "content": self.process_tool_calls(s, retry)})
        except LLMError:
            pass
        safe = lang.canned(_REPAIR, s.language) if s.language in _REPAIR else _REPAIR[lang.EN]
        s.messages.append({"role": "assistant", "content": [{"type": "text", "text": safe}]})
        return safe

    # ------------------------------------------------------------------ deterministic paths
    def _say(self, s: Session, retailer_text: str | None, reply: str) -> None:
        if retailer_text is not None:
            s.messages.append({"role": "user", "content": retailer_text or _NO_SPEECH})
        s.messages.append({"role": "assistant", "content": [{"type": "text", "text": reply}]})
        s.log("agent_response", text=reply, deterministic=True)

    def _do_not_call(self, s: Session, text_: str) -> TurnResult:
        self.executor.record_dnc(s, "retailer asked not to be called again")
        reply = lang.canned(lang.DNC_CLOSE, s.language)
        self._say(s, text_, reply)
        s.signal("DNC_RECORDED")
        self.executor.finish_call(s, "DO_NOT_CALL")
        return TurnResult(reply, s.state.value, s.language, True)

    def _cancel_confirmed_order(self, s: Session, text_: str) -> TurnResult:
        """Retailer wants to cancel an order that is already CONFIRMED.

        Deterministic: no model call, no cancellation, no stock release. One human escalation per order
        (repeats are recognised in the database), and an honest reply that a representative will help.
        """
        s.turn += 1
        s.log("retailer_message", text=text_)
        s.retailer_messages.append(text_)
        res = operations.request_confirmed_order_cancellation(s.retailer_id, s.order_id, redact(text_), s.call_id,
                                                              self.engine, self.clock())
        if res.ok:
            s.cancel_escalation_id = res.data["escalation_id"]
        s.log("order_change", change="confirmed_order_cancellation_escalated" if res.ok and not res.data.get("duplicate")
              else "confirmed_order_cancellation_repeat", order_id=s.order_id, ok=res.ok, code=res.code)
        if res.ok:
            reply = lang.cancel_confirmed_reply(s.language, s.order_id)
        else:                       # could not record it: still never claim a cancellation
            reply = lang.canned(lang.FALLBACKS, s.language)
        self._say(s, text_, reply)
        return TurnResult(reply, s.state.value, s.language, s.closed)

    def _unsupported_language(self, s: Session, text_: str, det: lang.LanguageDetection) -> TurnResult:
        s.log("safety", kind="unsupported_language", language=det.unsupported_name)
        s.pending_unsupported_offer = True
        reply = lang.UNSUPPORTED_OFFER
        self._say(s, text_, reply)
        return TurnResult(reply, s.state.value, s.language, False)

    def _unsupported_accept(self, s: Session, text_: str) -> TurnResult:
        """Retailer agreed to a human callback in a language we cannot serve."""
        self.executor.execute(s, f"sys-esc-{s.turn}", "escalate_to_human",
                              {"reason": "retailer speaks an unsupported language; human callback requested"})
        reply = lang.UNSUPPORTED_CLOSE
        self._say(s, text_, reply)
        self.executor.finish_call(s, "ESCALATED")
        return TurnResult(reply, s.state.value, s.language, True)

    def _degrade(self, s: Session, exc: LLMError, greeting: bool = False) -> dict[str, Any] | TurnResult:
        """The model is unavailable: apologise from a fixed template, hand over to a human, end safely.

        Tool side effects that already happened stay (each is atomic and idempotent); nothing is retried.
        """
        s.degraded = True
        s.log("error", where="llm", **exc.diagnostic())
        if s.order_id:
            reply = f"{lang.canned(lang.CLOSED_REPLY, s.language)} ({s.order_id})"
            outcome = "ORDER_PLACED"
        else:
            reply = lang.canned(lang.FALLBACKS, s.language)
            outcome = "ESCALATED"
            operations.escalate_to_human(s.retailer_id, f"AI assistant unavailable ({exc.kind})", "OTHER",
                                         s.call_id, None, self.engine, self.clock())
        if s.messages and s.messages[-1]["role"] == "user":           # keep user/assistant alternation valid
            s.messages.append({"role": "assistant", "content": [{"type": "text", "text": reply}]})
        s.log("agent_response", text=reply, deterministic=True)
        self.executor.finish_call(s, outcome, f"llm_error:{exc.kind}")
        if greeting:
            return {"ok": False, "code": "LLM_UNAVAILABLE", "reply": reply, "session_id": s.session_id,
                    "call_id": s.call_id, "state": s.state.value, "language": s.language}
        return TurnResult(reply, s.state.value, s.language, True, degraded=True)

    def _auto_finish(self, s: Session) -> None:
        """Terminal / side-exit states always close the call record, even if the model forgot end_call."""
        if s.closed:
            return
        if s.state in SIDE_EXITS or s.state in (S.CLOSE, S.NO_ORDER):
            self.executor.finish_call(s, "ORDER_PLACED" if s.order_id else _OUTCOME_FOR_STATE.get(s.state, "OTHER"))
