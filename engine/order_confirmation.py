"""Module 7 - Order confirmation: consent gate, stock revalidation, atomic reservation, order JSON."""
from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, text

from config.business_rules import (CART_CANCELLED, CART_CONFIRMED, CART_OPEN, CURRENCY, LOW_STOCK_LABEL,
                                   PRICING_BASIS)
from config.settings import AS_OF_DATE
from engine.clock import fmt_ts, utc_now
from engine.db import default_engine, write_transaction
from engine.inventory_service import InsufficientStockError, reserve_stock
from engine.order_manager import _load_cart, build_lines, money, record_unmet_demand
from engine.results import Result
from engine.retailer_service import is_do_not_call


def _existing_order(conn: Any, cart_id: int) -> dict[str, Any] | None:
    raw = conn.execute(text("SELECT order_json FROM orders WHERE cart_id = :c"), {"c": cart_id}).scalar()
    return json.loads(raw) if raw else None


def confirm_order(cart_id: int, explicit_yes: bool, utterance: str | None = None,
                  engine: Engine | None = None, now: datetime | None = None) -> Result:
    """Turn an open, read-back cart into a confirmed order - atomically.

    Refusals (nothing is written): no explicit ``True`` consent, empty cart, summary not read back
    since the last change, DNC retailer, or stock no longer sufficient. A second call for an already
    confirmed cart returns DUPLICATE_CONFIRMATION with the original order and reserves nothing.
    All reservations + the order record commit together or not at all (BEGIN IMMEDIATE write lock).
    """
    now = now or utc_now()
    with write_transaction(engine or default_engine()) as conn:
        cart = _load_cart(conn, cart_id)
        if cart is None:
            return Result(False, "CART_NOT_FOUND", "Cart not found.")
        if cart["status"] == CART_CONFIRMED:
            return Result(False, "DUPLICATE_CONFIRMATION", "Order already confirmed; nothing new was reserved.",
                          {"order": _existing_order(conn, cart_id)})
        if cart["status"] == CART_CANCELLED:
            return Result(False, "CART_CLOSED", "Cart is cancelled.")
        if explicit_yes is not True:  # strict: truthy strings/ints do not count
            return Result(False, "CONSENT_REQUIRED", "Explicit affirmative confirmation is required.")
        lines = build_lines(conn, cart_id, cart["distributor_id"], now)
        if not lines:
            return Result(False, "EMPTY_CART", "Cannot confirm an empty cart.")
        if cart["summary_version"] != cart["version"]:
            return Result(False, "SUMMARY_NOT_READ_BACK",
                          "The latest cart contents have not been read back to the retailer.")
        if is_do_not_call(conn, cart["retailer_id"]):
            return Result(False, "DO_NOT_CALL", "Retailer is on the do-not-call list.")

        # Revalidate stock NOW (it may have changed since items were added).
        short = [l for l in lines if l["quantity_units"] > l["available_units"]]
        if short:
            for l in short:
                record_unmet_demand(conn, cart, l["sku_id"], l["quantity_units"], l["available_units"],
                                    "STOCK_CHANGED_AT_CONFIRMATION", now)
            conn.execute(text("UPDATE carts SET summary_version = NULL WHERE cart_id = :c"), {"c": cart_id})
            return Result(False, "STOCK_CHANGED", "Stock changed since items were added; re-confirm with the retailer.",
                          {"shortages": [{"sku_id": l["sku_id"], "requested_units": l["quantity_units"],
                                          "available_units": l["available_units"]} for l in short]})

        order_id = f"ORD-{cart_id:06d}"
        try:
            reserve_stock(conn, cart["distributor_id"], cart["retailer_id"],
                          [(l["sku_id"], l["quantity_units"]) for l in lines], order_id, now)
        except InsufficientStockError as exc:  # defensive: lock makes this unreachable after the check above
            return Result(False, "STOCK_CHANGED", "Stock no longer sufficient.", {"shortages": exc.shortages})

        total = sum((money(l["line_value_inr"]) for l in lines), Decimal("0.00"))
        unmet = [dict(r) for r in conn.execute(text(
            "SELECT sku_id, requested_units, available_units, shortfall_units, context FROM unmet_demand "
            "WHERE cart_id = :c ORDER BY unmet_id"), {"c": cart_id}).mappings()]
        snapshot = max(l["snapshot_date"] for l in lines if l["snapshot_date"])
        flags = []
        if unmet:
            flags.append("UNMET_DEMAND_RECORDED")
        if any(l["stock_status_label"] == LOW_STOCK_LABEL for l in lines):
            flags.append("LOW_STOCK_LINE")
        if snapshot < AS_OF_DATE.isoformat():
            flags.append("STOCK_SNAPSHOT_OLDER_THAN_AS_OF_DATE")
        if not (utterance and utterance.strip()):
            flags.append("CONFIRMATION_UTTERANCE_MISSING")
        order = {
            "order_id": order_id, "cart_id": cart_id, "call_id": cart["call_id"],
            "retailer_id": cart["retailer_id"], "distributor_id": cart["distributor_id"],
            "status": "CONFIRMED",
            "confirmation": {"explicit_consent": True, "confirmed_at": fmt_ts(now),
                             "utterance": utterance.strip() if utterance and utterance.strip() else None},
            "lines": [{k: l[k] for k in ("sku_id", "product_name", "pack_size", "quantity_units",
                                         "unit_price_inr", "line_value_inr")} for l in lines],
            "total_units": sum(l["quantity_units"] for l in lines),
            "order_value_inr": float(total), "currency": CURRENCY, "pricing_basis": PRICING_BASIS,
            "inventory_snapshot_date": snapshot, "flags": flags, "unmet_demand": unmet,
        }
        conn.execute(text(
            "INSERT INTO orders (order_id, cart_id, retailer_id, distributor_id, order_value_inr, confirmed_at, "
            "confirmation_utterance, inventory_snapshot_date, order_json) VALUES "
            "(:o, :c, :r, :d, :v, :t, :u, :snap, :j)"),
            {"o": order_id, "c": cart_id, "r": cart["retailer_id"], "d": cart["distributor_id"],
             "v": float(total), "t": fmt_ts(now), "u": order["confirmation"]["utterance"], "snap": snapshot,
             "j": json.dumps(order, sort_keys=True)})
        for l in lines:
            conn.execute(text(
                "INSERT INTO order_lines (order_id, sku_id, quantity_units, unit_price_inr, line_value_inr) "
                "VALUES (:o, :s, :q, :p, :v)"),
                {"o": order_id, "s": l["sku_id"], "q": l["quantity_units"], "p": l["unit_price_inr"],
                 "v": l["line_value_inr"]})
        conn.execute(text("UPDATE carts SET status = :s, updated_at = :t WHERE cart_id = :c"),
                     {"s": CART_CONFIRMED, "t": fmt_ts(now), "c": cart_id})
        return Result(True, "ORDER_CONFIRMED", "Order confirmed and stock reserved.", {"order": order})
