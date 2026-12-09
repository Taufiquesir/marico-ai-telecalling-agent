"""Tool definitions exposed to Claude, with strict argument validation.

Only these tools exist. Identity (retailer_id), call_id, cart_id and distributor are NEVER tool
arguments: the executor injects them from the session, so the model cannot address another retailer,
cart or distributor. There is no SQL tool and no code-execution tool.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from config.business_rules import CALL_OUTCOMES, COMPLAINT_CATEGORIES
from agent.state_machine import MAIN_STATES, ORDER_STATES, State

S = State
ANY_OPEN = frozenset(s for s in State if s != S.CLOSE)
_BUILD_STATES = frozenset({S.BUILD_ORDER, S.CROSS_SELL, S.READ_BACK, S.EXPLICIT_CONFIRMATION})
_CART_STATES = frozenset({S.NEEDS_AND_STOCK, S.BUILD_ORDER, S.CROSS_SELL, S.READ_BACK, S.EXPLICIT_CONFIRMATION})
INTENTS: tuple[str, ...] = ("PROCEED", "WRONG_PERSON", "NOT_INTERESTED", "OFFER_CROSS_SELL", "CROSS_SELL_DECLINED")


class ToolArgumentError(ValueError):
    """Raised when a tool argument fails validation."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    properties: dict[str, dict[str, Any]] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    allowed_states: frozenset[State] = ANY_OPEN
    requires_verified: bool = True
    side_effect: bool = False

    def input_schema(self) -> dict[str, Any]:
        return {"type": "object", "properties": self.properties, "required": list(self.required),
                "additionalProperties": False}

    def definition(self) -> dict[str, Any]:
        """The dict sent to the Anthropic API as one entry of ``tools``."""
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema()}


def _str(desc: str, max_len: int = 300) -> dict[str, Any]:
    return {"type": "string", "description": desc, "maxLength": max_len}


TOOLS: dict[str, ToolSpec] = {t.name: t for t in (
    ToolSpec("get_retailer_context",
             "Get what is known about the retailer on this call. Before identity is verified it returns only the "
             "language and whether the retailer may be called; purchase history is never returned before verification.",
             requires_verified=False),
    ToolSpec("verify_identity",
             "Check the shop/owner name the retailer SAID against the records. Pass only words the retailer actually "
             "said. Never guess or reuse a name from elsewhere.",
             {"stated_name": _str("Shop or owner name exactly as the retailer said it", 80)}, ("stated_name",),
             frozenset({S.GREETING, S.IDENTITY_VERIFICATION}), requires_verified=False, side_effect=True),
    ToolSpec("report_retailer_intent",
             "Report a high-level intent so the call flow can advance. PROCEED = retailer agrees to talk now; "
             "WRONG_PERSON = person says this is not the named shop; NOT_INTERESTED = retailer declines to order; "
             "OFFER_CROSS_SELL = you are about to make ONE suggestion from the recommend result; "
             "CROSS_SELL_DECLINED = retailer said no to the suggestion.",
             {"intent": {"type": "string", "enum": list(INTENTS)}}, ("intent",), requires_verified=False,
             side_effect=True),
    ToolSpec("search_products",
             "Search the Marico catalogue by product name, brand, Hindi alias or pack size. If several SKUs match you "
             "get a candidate list: ask the retailer which one; never pick for them.",
             {"query": _str("What the retailer said about the product", 120)}, ("query",),
             _CART_STATES),
    ToolSpec("check_stock",
             "Check available units of a SKU at this retailer's distributor.",
             {"sku_id": _str("SKU id returned by search_products or recommend, e.g. P001", 12)}, ("sku_id",),
             _CART_STATES),
    ToolSpec("recommend",
             "Get replenishment suggestions (and at most one cross-sell) for this retailer, with quantities, prices "
             "and stock already validated. Only mention what this returns.", {}, (), _CART_STATES),
    ToolSpec("add_item",
             "Add a SKU to the order (replaces the quantity if already present). quantity_text must quote the "
             "retailer's own words, e.g. 'pandrah' or '15 pieces'; it is parsed and validated for you.",
             {"sku_id": _str("SKU id from search_products or recommend", 12),
              "quantity_text": _str("The retailer's words for the quantity", 60)}, ("sku_id", "quantity_text"),
             _CART_STATES, side_effect=True),
    ToolSpec("update_item",
             "Change the quantity of a SKU already in the order (latest quantity wins).",
             {"sku_id": _str("SKU id", 12), "quantity_text": _str("The retailer's words for the new quantity", 60)},
             ("sku_id", "quantity_text"), _CART_STATES, side_effect=True),
    ToolSpec("remove_item", "Remove a SKU from the order.", {"sku_id": _str("SKU id", 12)}, ("sku_id",),
             _CART_STATES, side_effect=True),
    ToolSpec("get_summary",
             "Get the order summary (lines, prices, total) to READ BACK to the retailer. Required before asking for "
             "confirmation, and again after any change.", {}, (), _BUILD_STATES, side_effect=True),
    ToolSpec("confirm_order",
             "Place the order. Takes no arguments: it only works after you read back the latest summary AND the "
             "retailer's latest message was an explicit yes (checked by the system, not by you).", {}, (),
             frozenset({S.EXPLICIT_CONFIRMATION}), side_effect=True),
    ToolSpec("cancel_order", "Cancel the open (not yet confirmed) order when the retailer withdraws it.", {}, (),
             _CART_STATES, side_effect=True),
    ToolSpec("schedule_callback",
             "Schedule a callback the retailer asked for (e.g. busy). requested_for is an absolute local datetime "
             "ISO string such as 2026-11-20T17:00:00, computed from the current time given in the state block. "
             "Never push an order when the retailer is busy.",
             {"requested_for": _str("ISO datetime, e.g. 2026-11-20T17:00:00", 25), "reason": _str("Short reason", 120)},
             ("requested_for",), requires_verified=False, side_effect=True),
    ToolSpec("log_complaint",
             "Record a complaint (e.g. wrong quantity delivered) and escalate it to a human.",
             {"description": _str("What the retailer complained about", 300),
              "category": {"type": "string", "enum": list(COMPLAINT_CATEGORIES)}}, ("description",),
             side_effect=True),
    ToolSpec("escalate_to_human",
             "Hand over to a human representative (retailer asked for one, or you cannot handle the request).",
             {"reason": _str("Why", 200)}, ("reason",), requires_verified=False, side_effect=True),
    ToolSpec("set_do_not_call",
             "Record that the retailer does not want to be called again. Use immediately when asked.",
             {"reason": _str("Short reason", 120)}, (), requires_verified=False, side_effect=True),
    ToolSpec("log_market_insight",
             "Record useful market information the retailer volunteered (e.g. a competitor promotion). No order is created.",
             {"text": _str("The insight", 300), "insight_type": _str("Category, e.g. COMPETITOR_ACTIVITY", 40)},
             ("text",), side_effect=True),
    ToolSpec("end_call",
             "End the call with an outcome. ORDER_PLACED is only accepted after confirm_order succeeded.",
             {"outcome": {"type": "string", "enum": list(CALL_OUTCOMES)}, "notes": _str("Optional note", 200)},
             ("outcome",), requires_verified=False, side_effect=True),
)}


def tool_definitions() -> list[dict[str, Any]]:
    """All tool definitions in the order sent to the API (stable, so prompt caching stays valid)."""
    return [t.definition() for t in TOOLS.values()]


def validate_arguments(spec: ToolSpec, args: Any) -> dict[str, Any]:
    """Strict validation: dict only, no unknown keys, required present, types/enums/lengths enforced."""
    if not isinstance(args, dict):
        raise ToolArgumentError("arguments must be an object")
    extra = set(args) - set(spec.properties)
    if extra:
        raise ToolArgumentError(f"unexpected argument(s): {sorted(extra)}")
    clean: dict[str, Any] = {}
    for name in spec.required:
        if name not in args:
            raise ToolArgumentError(f"missing required argument '{name}'")
    for name, value in args.items():
        prop = spec.properties[name]
        if not isinstance(value, str):
            raise ToolArgumentError(f"'{name}' must be a string")
        value = value.strip()
        if name in spec.required and not value:
            raise ToolArgumentError(f"'{name}' must not be empty")
        if len(value) > prop.get("maxLength", 300):
            raise ToolArgumentError(f"'{name}' is too long")
        if "enum" in prop and value not in prop["enum"]:
            raise ToolArgumentError(f"'{name}' must be one of {prop['enum']}")
        if any(ord(c) < 32 for c in value):
            raise ToolArgumentError(f"'{name}' contains control characters")
        clean[name] = value
    return clean
