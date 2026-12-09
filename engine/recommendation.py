"""Module 5 - Recommendation engine (deterministic, stock-aware, explainable)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import Engine, text

from config.business_rules import (CROSS_SELL_RULES, MAX_CROSS_SELLS_PER_CALL, NO_CROSS_SELL_FLAG,
                                   STOCK_SAFETY_GROWTH_FACTOR)
from engine.db import connection_scope
from engine.inventory_service import check_stock
from engine.product_service import Product, get_product_by_sku
from engine.retailer_service import is_do_not_call


@dataclass
class RecommendationItem:
    """One recommended SKU with the numbers that justify it."""

    sku_id: str
    product_name: str
    pack_size: str
    kind: str                      # REPLENISHMENT | CROSS_SELL
    suggested_quantity: int | None  # None = formula inputs unavailable; ask the retailer
    available_units: int
    unit_price_inr: float
    reasoning: str
    basis: dict[str, Any] = field(default_factory=dict)


@dataclass
class Recommendation:
    """Result of recommend(). ``status``: OK | UNKNOWN_RETAILER | DO_NOT_CALL."""

    status: str
    retailer_id: str
    distributor_id: str | None = None
    items: list[RecommendationItem] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    cross_sell_flag: str | None = None
    cross_sell_note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def round_half_up(x: float) -> int:
    """Round .5 upwards (Python's round() is banker's rounding, which would surprise people)."""
    return int(Decimal(str(x)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def suggested_quantity(avg_monthly: int, freq_days: int, last_qty: int, prev_qty: int,
                       available: int) -> tuple[int, dict[str, int]]:
    """min( round(avg_monthly * freq/30), round(1.2 * max(last, prev)), available ), floored at 0."""
    need = round_half_up(avg_monthly * freq_days / 30)
    cap = round_half_up(STOCK_SAFETY_GROWTH_FACTOR * max(last_qty, prev_qty))
    qty = max(0, min(need, cap, available))
    return qty, {"cycle_need": need, "history_cap": cap, "available_stock": available}


def _matches(p: Product, filters: dict[str, list[str]]) -> bool:
    attr = {"Brand": p.brand, "Product_Name": p.product_name, "Pack_Size": p.pack_size, "Category": p.category}
    return all(attr[k] in allowed for k, allowed in filters.items())


def recommend(retailer_id: str, engine: Engine | None = None, now: datetime | None = None) -> Recommendation:
    """Due-replenishment SKUs first (most overdue first), then at most one validated cross-sell.

    * A SKU is DUE when Days_Since_Last_Order >= the retailer's Purchase_Frequency_Days.
    * Stock is read from the retailer's MAPPED distributor only (net of reservations).
    * Out-of-stock SKUs and SKUs whose formula quantity is 0 are listed in ``skipped``, with reasons.
    * Do-not-call and unknown retailers receive no recommendations.
    NOTE: output contains purchase-history-derived facts; the caller must only voice it after identity
    verification (see retailer_service).
    """
    with connection_scope(engine, None) as conn:
        ret = conn.execute(text(
            "SELECT m.Distributor_ID, p.Purchase_Frequency_Days, p.Cross_Sell_Opportunity "
            "FROM retailer_master m LEFT JOIN retailer_preferences p ON p.Retailer_ID = m.Retailer_ID "
            "WHERE m.Retailer_ID = :r"), {"r": retailer_id}).first() if isinstance(retailer_id, str) else None
        if ret is None:
            return Recommendation("UNKNOWN_RETAILER", str(retailer_id))
        if is_do_not_call(conn, retailer_id):
            return Recommendation("DO_NOT_CALL", retailer_id, ret[0])
        dist, freq, flag = ret
        rec = Recommendation("OK", retailer_id, dist, cross_sell_flag=flag)
        if freq is None or freq <= 0:
            rec.skipped.append({"sku_id": None, "reason": "NO_PURCHASE_FREQUENCY"})
            return rec
        hist = conn.execute(text(
            "SELECT SKU_ID, Last_Order_Quantity_Units, Previous_Order_Quantity_Units, "
            "Average_Monthly_Quantity_Units, Days_Since_Last_Order FROM purchase_history "
            "WHERE Retailer_ID = :r ORDER BY SKU_ID"), {"r": retailer_id}).all()
        history = {h[0]: h for h in hist}

        def build(sku: str, kind: str, why: str, extra: dict[str, Any]) -> RecommendationItem | None:
            product = get_product_by_sku(sku, conn=conn)
            stock = check_stock(dist, sku, conn=conn, now=now)
            if product is None:
                rec.skipped.append({"sku_id": sku, "reason": "UNKNOWN_SKU"}); return None
            if not stock.in_stock:
                rec.skipped.append({"sku_id": sku, "kind": kind, "reason": "OUT_OF_STOCK",
                                    "available_units": stock.available_units}); return None
            h = history.get(sku)
            qty: int | None = None
            basis: dict[str, Any] = {"available_units": stock.available_units, "distributor_id": dist, **extra}
            if h:
                qty, terms = suggested_quantity(h[3], freq, h[1], h[2], stock.available_units)
                basis |= terms | {"average_monthly_quantity": h[3], "purchase_frequency_days": freq,
                                  "last_order_quantity": h[1], "previous_order_quantity": h[2],
                                  "days_since_last_order": h[4]}
                if qty == 0:
                    rec.skipped.append({"sku_id": sku, "kind": kind, "reason": "COMPUTED_QUANTITY_ZERO", **terms})
                    return None
                why += (f" Suggested {qty} = min(cycle need {terms['cycle_need']}, 1.2 x max(last, previous) "
                        f"{terms['history_cap']}, available {terms['available_stock']}).")
            else:
                why += " No own purchase history, so no formula quantity; ask the retailer for the quantity."
            return RecommendationItem(sku, product.product_name, product.pack_size, kind, qty,
                                      stock.available_units, product.billing_price_inr, why, basis)

        due: list[tuple[float, str]] = []
        for sku, h in history.items():
            if h[4] is not None and h[4] >= freq:
                due.append((h[4] / freq, sku))
            else:
                rec.skipped.append({"sku_id": sku, "kind": "REPLENISHMENT", "reason": "NOT_DUE",
                                    "days_since_last_order": h[4], "purchase_frequency_days": freq})
        for ratio, sku in sorted(due, key=lambda t: (-t[0], t[1])):
            d = history[sku][4]
            item = build(sku, "REPLENISHMENT",
                         f"Due for replenishment: last ordered {d} days ago vs a {freq}-day purchase cycle "
                         f"({ratio:.2f}x overdue).", {"overdue_ratio": round(ratio, 4)})
            if item:
                rec.items.append(item)

        rec.items += _cross_sell(conn, rec, flag, history, build)
        return rec


def _cross_sell(conn: Any, rec: Recommendation, flag: str | None, history: dict[str, Any], build: Any) -> list[RecommendationItem]:
    """At most MAX_CROSS_SELLS_PER_CALL item, after validating the flag against history and stock."""
    if not flag or flag == NO_CROSS_SELL_FLAG:
        rec.cross_sell_note = "No cross-sell flag."
        return []
    rule = CROSS_SELL_RULES.get(flag)
    if rule is None:
        rec.cross_sell_note = f"Unknown cross-sell flag {flag!r}; ignored."
        return []
    catalogue = [get_product_by_sku(r[0], conn=conn) for r in
                 conn.execute(text("SELECT SKU_ID FROM product_master ORDER BY SKU_ID"))]
    if not any(_matches(p, rule["history"]) and p.sku_id in history for p in catalogue if p):
        rec.cross_sell_note = f"Flag {flag!r} rejected: no matching purchase history."
        return []
    taken = {i.sku_id for i in rec.items}
    targets = [p for p in catalogue if p and _matches(p, rule["target"]) and p.sku_id not in taken]
    targets.sort(key=lambda p: (p.sku_id not in history, p.sku_id))  # SKUs with history first
    out: list[RecommendationItem] = []
    for p in targets:
        item = build(p.sku_id, "CROSS_SELL", f"Cross-sell flag '{flag}' is supported by purchase history.",
                     {"cross_sell_flag": flag})
        if item:
            out.append(item)
            break
    rec.cross_sell_note = ("Cross-sell added." if out else
                           f"Flag {flag!r} supported by history but no candidate is in stock / already recommended.")
    return out[:MAX_CROSS_SELLS_PER_CALL]
