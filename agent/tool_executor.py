"""Executes tool calls requested by the model - the policy layer between Claude and the engine.

The model proposes; this module disposes. For every call it:
1. rejects unknown tools and malformed arguments (tools.validate_arguments);
2. enforces the state machine (tool allowed in this state?) and identity (verified?);
3. injects retailer_id / call_id / cart_id / distributor from the SESSION (never from the model);
4. applies tool-specific guards (quantity must be quoted from the retailer, consent must be a Python-
   classified explicit yes, SKUs must have come from search/recommend, ...);
5. calls the Phase 1 engine, which holds all business rules;
6. feeds state-machine signals and returns a JSON string for the tool_result block.
Re-delivery of the same tool_use_id returns the stored outcome without re-running the side effect.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Engine

from agent import language as lang
from agent.safety import classify_confirmation, detect_wrong_person
from agent.session import Session
from agent.state_machine import State
from agent.tools import TOOLS, ToolArgumentError, validate_arguments
from config.settings import (AGENT_CALLBACK_MAX_DAYS, AGENT_IDENTITY_MAX_ATTEMPTS, AGENT_QUANTITY_LOOKBACK_MESSAGES)
from engine.identity_matching import name_tokens, words_match
from engine import (inventory_service, operations, order_confirmation, order_manager, product_service,
                    quantity_parser, recommendation, retailer_service)
from engine.clock import utc_now
from engine.results import Result

S = State
_WS = re.compile(r"\s+")


def _norm(s: str) -> str:
    return _WS.sub(" ", s.casefold()).strip()


@dataclass
class ToolOutcome:
    tool_use_id: str
    name: str
    ok: bool
    code: str
    content: str            # JSON string placed in the tool_result block
    is_error: bool = False  # tool_result is_error flag (policy / validation failures)


def _json(ok: bool, code: str, message: str = "", data: Any = None) -> str:
    return json.dumps({"ok": ok, "code": code, "message": message, "data": data or {}}, ensure_ascii=False, default=str)


class ToolExecutor:
    def __init__(self, engine: Engine, clock=utc_now) -> None:
        self.engine, self.clock = engine, clock

    # ------------------------------------------------------------------ entry point
    def execute(self, session: Session, tool_use_id: str, name: str, raw_args: Any) -> ToolOutcome:
        with session.lock:
            if tool_use_id in session.executed:      # idempotent re-delivery: no second side effect
                return session.executed[tool_use_id]
            session.log("tool_call", tool=name, args=raw_args, state=session.state.value)
            outcome = self._run(session, tool_use_id, name, raw_args)
            session.executed[tool_use_id] = outcome
            session.tool_history.append({"tool": name, "ok": outcome.ok, "code": outcome.code,
                                         "state_after": session.state.value})
            session.log("tool_result", tool=name, ok=outcome.ok, code=outcome.code, result=outcome.content[:400])
            return outcome

    def _refuse(self, tid: str, name: str, code: str, message: str) -> ToolOutcome:
        return ToolOutcome(tid, name, False, code, _json(False, code, message), is_error=True)

    def _run(self, session: Session, tid: str, name: str, raw_args: Any) -> ToolOutcome:
        spec = TOOLS.get(name)
        if spec is None:
            return self._refuse(tid, name, "UNKNOWN_TOOL", f"No such tool: {name[:40]!r}.")
        try:
            args = validate_arguments(spec, raw_args if raw_args is not None else {})
        except ToolArgumentError as exc:
            return self._refuse(tid, name, "INVALID_ARGUMENTS", str(exc))
        if session.closed and name != "end_call":
            return self._refuse(tid, name, "CALL_CLOSED", "The call is already closed.")
        allowed = spec.allowed_states | ({S.CLOSE} if name == "end_call" else frozenset())
        if session.state not in allowed:
            return self._refuse(tid, name, "NOT_ALLOWED_IN_STATE",
                                f"{name} cannot be used while the call is in state {session.state.value}.")
        if spec.requires_verified and not session.verified:
            return self._refuse(tid, name, "IDENTITY_NOT_VERIFIED",
                                "Verify the retailer's identity before using this tool.")
        handler = getattr(self, f"_t_{name}")
        try:
            result: Result = handler(session, args)
        except Exception as exc:  # noqa: BLE001 - never let a tool crash the call
            session.log("error", where=f"tool:{name}", error=type(exc).__name__)
            return ToolOutcome(tid, name, False, "INTERNAL_ERROR",
                               _json(False, "INTERNAL_ERROR", "The system could not complete that action."), True)
        return ToolOutcome(tid, name, result.ok, result.code, _json(result.ok, result.code, result.message, result.data),
                           is_error=False)

    # ------------------------------------------------------------------ helpers
    def _now(self) -> datetime:
        return self.clock()

    def _ground(self, session: Session, *amounts: Any) -> None:
        for a in amounts:
            if isinstance(a, (int, float)):
                session.grounded_amounts.add(round(float(a), 2))

    def _ensure_cart(self, session: Session) -> Result | None:
        """Create the cart lazily (so a refused order leaves no empty cart). Returns a failure Result or None."""
        if session.cart_id is not None:
            return None
        res = order_manager.create_cart(session.retailer_id, session.call_id, self.engine, self._now())
        if res.ok:
            session.cart_id = res.data["cart_id"]
            session.log("order_change", change="cart_created", cart_id=session.cart_id)
            return None
        return res

    def _quantity_is_quoted(self, session: Session, sku_id: str, quantity_text: str) -> bool:
        """The quantity text must come from the retailer's own words (or accept a quantity we proposed)."""
        recent = " ".join(session.retailer_messages[-AGENT_QUANTITY_LOOKBACK_MESSAGES:])
        if re.search(rf"(?<!\w){re.escape(_norm(quantity_text))}(?!\w)", _norm(recent)):   # whole words only: '50' is not in '500'
            return True
        proposed = session.suggested_qty.get(sku_id)
        if proposed is not None and quantity_text.strip() == str(proposed) and session.retailer_messages:
            return classify_confirmation(session.retailer_messages[-1]).kind in ("EXPLICIT_YES", "AMBIGUOUS")
        return False

    def _modify(self, session: Session, name: str, args: dict[str, Any]) -> Result:
        sku = args["sku_id"].upper()
        if sku not in session.known_skus:
            return Result(False, "UNKNOWN_SKU", "Use search_products or recommend first; that SKU has not been identified in this call.")
        if not self._quantity_is_quoted(session, sku, args["quantity_text"]):
            return Result(False, "QUANTITY_NOT_STATED",
                          "quantity_text must quote what the retailer said. Ask the retailer for the quantity.")
        parsed = quantity_parser.parse_quantity(args["quantity_text"], sku, session.retailer_id, engine=self.engine)
        if parsed.status != "OK" or parsed.quantity is None:
            return Result(False, f"QUANTITY_{parsed.status}", parsed.message, {"code": parsed.code})
        if name == "update_item" and session.cart_id is None:
            return Result(False, "ITEM_NOT_IN_CART", "There is no open order yet; use add_item.")
        failure = self._ensure_cart(session)
        if failure:
            return failure
        fn = order_manager.add_item if name == "add_item" else order_manager.update_item
        res = fn(session.cart_id, sku, parsed.quantity, self.engine, self._now())
        if res.ok:
            session.log("order_change", change=name, sku_id=sku, quantity=parsed.quantity, cart_id=session.cart_id)
            session.signal("CART_MODIFIED")
        return res

    # ------------------------------------------------------------------ tools
    def _t_get_retailer_context(self, s: Session, a: dict[str, Any]) -> Result:
        ctx = retailer_service.get_retailer_context(s.retailer_id, s.call_id, self.engine)
        if not ctx.found:
            return Result(False, "UNKNOWN_RETAILER", "Retailer not found.")
        if not ctx.identity_verified:
            return Result(True, "CONTEXT_UNVERIFIED", "Identity not verified: no purchase history is available.", {
                "retailer_name": ctx.retailer_name, "preferred_language": ctx.preferred_language,
                "identity_verified": False})
        data = ctx.as_dict()
        data.pop("distributor_id", None)
        for row in (ctx.purchase_history or []):
            if isinstance(row, dict) and row.get("SKU_ID"):
                s.known_skus.add(str(row["SKU_ID"]))
        return Result(True, "CONTEXT", "Retailer context.", data)

    def _t_verify_identity(self, s: Session, a: dict[str, Any]) -> Result:
        """Match what the retailer SAID against the registered name (Devanagari / Latin / spelling variants).

        A mismatch is NOT proof of a wrong person: speech recognition often mishears shop names. Up to
        AGENT_IDENTITY_MAX_ATTEMPTS clarification attempts are allowed; after that the call is NOT ended, a human
        verification or a callback is offered and nothing about the shop is shared. Only an explicit statement by the
        person ("wrong number") ends the call, through report_retailer_intent.
        """
        if s.identity_locked:
            return self._identity_unresolved(s)
        stated = a["stated_name"]
        said_words = [w for m in s.retailer_messages for w in name_tokens(m)]
        stated_words = name_tokens(stated)
        if not stated_words or not all(any(words_match(w, sw) for sw in said_words) for w in stated_words):
            return Result(False, "NAME_NOT_STATED", "That name was not said by the retailer. Ask them to state their shop or owner name.")
        res = retailer_service.verify_identity(s.retailer_id, stated, s.call_id, self.engine, self._now())
        if res.verified:
            s.verified = True
            s.signal("IDENTITY_VERIFIED")
            return Result(True, "IDENTITY_VERIFIED", "Identity verified.")
        s.identity_attempts += 1
        s.log("identity_check", status=res.status, attempt=s.identity_attempts)
        if s.identity_locked:
            return self._identity_unresolved(s)
        s.signal("TURN_COMPLETED")
        code = "IDENTITY_PARTIAL" if res.status == "PARTIAL_MATCH" else "IDENTITY_NOT_VERIFIED"
        say = lang.identity_clarify_prompt(s.language, s.script, s.identity_attempts)
        return Result(False, code, (
            f"The name could not be matched (attempt {s.identity_attempts} of {AGENT_IDENTITY_MAX_ATTEMPTS}). This is NOT a "
            "wrong person: speech may have been misheard. Do not end the call and do not report WRONG_PERSON. Politely ask "
            "the retailer to say the shop name once more, in this spirit: " + say), {"suggested_reply": say})

    def _identity_unresolved(self, s: Session) -> Result:
        offer = lang.identity_unresolved_offer(s.language, s.script)
        return Result(False, "IDENTITY_UNRESOLVED", (
            "Identity could not be verified after several attempts. Share nothing about the shop and do not end the call "
            "abruptly. Offer the retailer either (a) a call from a representative to verify - if they accept, call "
            "escalate_to_human with reason 'identity could not be verified by the assistant' - or (b) a callback - if they "
            "accept, call schedule_callback. Say this in spirit: " + offer), {"suggested_reply": offer})

    def _t_report_retailer_intent(self, s: Session, a: dict[str, Any]) -> Result:
        intent = a["intent"]
        if intent == "WRONG_PERSON":
            # Only the person's own explicit words end the call this way (never a name mismatch, never the model's guess).
            if not (s.retailer_messages and detect_wrong_person(s.retailer_messages[-1])):
                return Result(False, "WRONG_PERSON_NOT_CONFIRMED", (
                    "The person has not clearly said that this is a wrong number or the wrong person, so the call must "
                    "not end. Politely ask them to confirm the shop name, or whether you have the right number."))
            s.signal("WRONG_PERSON_REPORTED")
            return Result(s.state == S.WRONG_PERSON, "WRONG_PERSON", "Confirmed by the person. Apologise, share nothing, and end the call.")
        if not s.verified:
            return Result(False, "IDENTITY_NOT_VERIFIED", "Verify identity first.")
        if intent == "PROCEED":
            if s.state != S.PERMISSION:
                return Result(True, "NO_CHANGE", "Already past the permission step.")
            s.signal("PERMISSION_GRANTED")
            return Result(True, "PERMISSION_GRANTED", "Retailer agreed to talk.")
        if intent == "NOT_INTERESTED":
            s.signal("NOT_INTERESTED")
            return Result(s.state == S.NO_ORDER, "NOT_INTERESTED", "Accept politely, do not push, then end the call.")
        if intent == "OFFER_CROSS_SELL":
            if not s.cross_sell_available or s.cross_sell_offered or s.state != S.BUILD_ORDER:
                return Result(False, "CROSS_SELL_NOT_AVAILABLE", "No cross-sell may be offered now (max one, only from recommend).")
            s.cross_sell_offered = True
            s.signal("CROSS_SELL_OFFERED")
            return Result(True, "CROSS_SELL_OFFERED", "Make ONE gentle suggestion.")
        s.signal("CROSS_SELL_DECLINED")   # CROSS_SELL_DECLINED
        return Result(True, "CROSS_SELL_DECLINED", "Accept the refusal; do not suggest again.")

    def _t_search_products(self, s: Session, a: dict[str, Any]) -> Result:
        res = product_service.search_products(a["query"], self.engine)
        cands = [{"sku_id": p.sku_id, "name": p.product_name, "brand": p.brand, "pack_size": p.pack_size,
                  "unit_price_inr": p.billing_price_inr} for p in res.candidates[:8]]
        for p in res.candidates[:8]:
            s.known_skus.add(p.sku_id)
            self._ground(s, p.billing_price_inr)
        return Result(res.status != "NO_MATCH", res.status, {
            "MATCH": "One product matched." + (" Confirm it with the retailer before adding." if res.requires_confirmation else ""),
            "AMBIGUOUS": "Several products match: ask the retailer which one. Do not choose.",
            "NO_MATCH": "No product matched; ask the retailer to describe it again."}[res.status],
            {"candidates": cands, "requires_confirmation": res.requires_confirmation})

    def _t_check_stock(self, s: Session, a: dict[str, Any]) -> Result:
        sku = a["sku_id"].upper()
        if product_service.get_product_by_sku(sku, self.engine) is None:
            return Result(False, "UNKNOWN_SKU", "No such SKU.")
        st = inventory_service.check_stock(s.distributor_id, sku, self.engine, now=self._now())
        return Result(True, "STOCK", "Stock position.", {"sku_id": sku, "available_units": st.available_units,
                                                         "in_stock": st.in_stock})

    def _t_recommend(self, s: Session, a: dict[str, Any]) -> Result:
        rec = recommendation.recommend(s.retailer_id, self.engine, self._now())
        if rec.status != "OK":
            return Result(False, rec.status, "No recommendation available.")
        items = []
        for it in rec.items:
            s.known_skus.add(it.sku_id)
            if it.suggested_quantity is not None:
                s.suggested_qty[it.sku_id] = it.suggested_quantity
            self._ground(s, it.unit_price_inr)
            if it.kind == "CROSS_SELL":
                s.cross_sell_available = True
            items.append({"sku_id": it.sku_id, "name": it.product_name, "pack_size": it.pack_size, "kind": it.kind,
                          "suggested_quantity": it.suggested_quantity, "available_units": it.available_units,
                          "unit_price_inr": it.unit_price_inr, "reason": it.reasoning})
        return Result(True, "RECOMMENDATIONS", "Mention only these items; quantities are suggestions the retailer must accept.",
                      {"items": items, "skipped": [{"sku_id": x.get("sku_id"), "reason": x.get("reason")} for x in rec.skipped]})

    def _t_add_item(self, s: Session, a: dict[str, Any]) -> Result:
        return self._modify(s, "add_item", a)

    def _t_update_item(self, s: Session, a: dict[str, Any]) -> Result:
        return self._modify(s, "update_item", a)

    def _t_remove_item(self, s: Session, a: dict[str, Any]) -> Result:
        if s.cart_id is None:
            return Result(False, "ITEM_NOT_IN_CART", "There is no open order.")
        res = order_manager.remove_item(s.cart_id, a["sku_id"].upper(), self.engine, self._now())
        if res.ok:
            s.log("order_change", change="remove_item", sku_id=a["sku_id"].upper(), cart_id=s.cart_id)
            s.signal("CART_MODIFIED")
        return res

    def _t_get_summary(self, s: Session, a: dict[str, Any]) -> Result:
        if s.cart_id is None:
            return Result(False, "EMPTY_CART", "There is no order to summarise yet.")
        res = order_manager.get_summary(s.cart_id, self.engine, True, self._now())
        if not res.ok:
            return res
        if not res.data["lines"]:
            return Result(False, "EMPTY_CART", "The order is empty; nothing to read back.")
        self._ground(s, res.data["order_value_inr"], *[l.get("unit_price_inr") for l in res.data["lines"]],
                     *[l.get("line_value_inr") for l in res.data["lines"]])
        s.signal("READ_BACK_DONE")
        return res

    def _t_confirm_order(self, s: Session, a: dict[str, Any]) -> Result:
        consent = s.consent
        if s.cart_id is None:
            return Result(False, "EMPTY_CART", "There is no order to confirm.")
        if consent is None or not consent.explicit_yes:
            return Result(False, "CONSENT_REQUIRED",
                          "The retailer's latest message was not an explicit yes. Ask again clearly; do not confirm.")
        s.consent = None                      # one consent = one confirmation attempt
        res = order_confirmation.confirm_order(s.cart_id, True, consent.utterance, self.engine, self._now())
        if res.ok:
            order = res.data.get("order") or res.data
            s.order_id = order.get("order_id") if isinstance(order, dict) else None
            if s.order_id:
                s.grounded_order_ids.add(s.order_id)
            if isinstance(order, dict):
                self._ground(s, order.get("order_value_inr"), order.get("total_value_inr"))
            s.log("order_change", change="order_confirmed", order_id=s.order_id)
            s.signal("ORDER_CONFIRMED")
        return res

    def _t_cancel_order(self, s: Session, a: dict[str, Any]) -> Result:
        if s.order_id:
            return Result(False, "ORDER_ALREADY_CONFIRMED", "A confirmed order cannot be cancelled here; escalate to a human.")
        if s.cart_id is None:
            s.signal("ORDER_CANCELLED")
            return Result(True, "NOTHING_TO_CANCEL", "There was no open order.")
        res = order_manager.cancel_cart(s.cart_id, self.engine, self._now())
        if res.ok:
            s.log("order_change", change="cart_cancelled", cart_id=s.cart_id)
            s.signal("ORDER_CANCELLED")
        return res

    def _t_schedule_callback(self, s: Session, a: dict[str, Any]) -> Result:
        try:
            when = datetime.fromisoformat(a["requested_for"])
        except ValueError:
            return Result(False, "INVALID_TIME", "requested_for must be an ISO datetime like 2026-11-20T17:00:00.")
        if when.tzinfo is not None:
            return Result(False, "INVALID_TIME", "Use local time without a timezone offset.")
        now = self._now()
        if when <= now or when > now + timedelta(days=AGENT_CALLBACK_MAX_DAYS):
            return Result(False, "INVALID_TIME", f"The callback time must be in the future, within {AGENT_CALLBACK_MAX_DAYS} days. Ask the retailer again.")
        reason = a.get("reason") or "retailer requested callback"
        if s.order_id is None:
            res = operations.record_busy(s.call_id, when, reason, self.engine, now)   # also drops any open cart
            if res.ok:
                s.call_ended, s.cart_id = True, None
        else:
            res = operations.schedule_callback(s.retailer_id, when, reason, s.call_id, self.engine, now)
        if res.ok:
            s.signal("CALLBACK_SCHEDULED")
        return res

    def _t_log_complaint(self, s: Session, a: dict[str, Any]) -> Result:
        res = operations.log_complaint(s.retailer_id, a["description"], a.get("category", "OTHER"), s.call_id,
                                       True, self.engine, self._now())
        if res.ok:
            s.signal("ESCALATED")
        return res

    def _t_escalate_to_human(self, s: Session, a: dict[str, Any]) -> Result:
        res = operations.escalate_to_human(s.retailer_id, a["reason"], "HUMAN_REQUEST", s.call_id, None,
                                           self.engine, self._now())
        if res.ok:
            s.signal("ESCALATED")
        return res

    def _t_set_do_not_call(self, s: Session, a: dict[str, Any]) -> Result:
        return self.record_dnc(s, a.get("reason") or "retailer asked not to be called")

    def record_dnc(self, s: Session, reason: str) -> Result:
        """Shared by the tool and by the deterministic DNC fast path in the conversation layer."""
        res = operations.set_do_not_call(s.retailer_id, reason, s.call_id, self.engine, self._now())
        if res.ok:
            if s.cart_id is not None and s.order_id is None:
                order_manager.cancel_cart(s.cart_id, self.engine, self._now())
            s.signal("DNC_RECORDED")
        return res

    def _t_log_market_insight(self, s: Session, a: dict[str, Any]) -> Result:
        return operations.log_market_insight(s.retailer_id, a["text"], a.get("insight_type", "GENERAL"), s.call_id,
                                             self.engine, self._now())

    def _t_end_call(self, s: Session, a: dict[str, Any]) -> Result:
        outcome = a["outcome"]
        if outcome == "ORDER_PLACED" and not s.order_id:
            return Result(False, "NO_CONFIRMED_ORDER", "ORDER_PLACED is only valid after confirm_order succeeded.")
        if s.order_id:
            outcome = "ORDER_PLACED"
        return self.finish_call(s, outcome, a.get("notes"))

    def finish_call(self, s: Session, outcome: str, notes: str | None = None) -> Result:
        if s.call_ended:
            s.closed = True
            s.signal("CALL_ENDED")
            return Result(True, "CALL_ENDED", "Call already ended.")
        if s.cart_id is not None and s.order_id is None:
            order_manager.cancel_cart(s.cart_id, self.engine, self._now())
        res = operations.end_call(s.call_id, outcome, notes, self.engine, self._now())
        if res.ok or res.code == "CALL_ALREADY_ENDED":
            s.call_ended, s.closed = True, True
            s.signal("CALL_ENDED")
            s.log("session_closed", outcome=outcome)
        return res
