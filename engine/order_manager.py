"""Module 6 - Order state manager (carts). Stock is validated here but only reserved at confirmation."""
from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import Connection, Engine, text

from config.business_rules import CART_CANCELLED, CART_OPEN
from engine.clock import fmt_ts, utc_now
from engine.db import default_engine, write_transaction
from engine.inventory_service import check_stock
from engine.product_service import get_product_by_sku
from engine.results import Result
from engine.retailer_service import is_do_not_call


def money(value: Decimal | float | int) -> Decimal:
    """Round to paise, half-up (deterministic)."""
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _fail(code: str, message: str, **data: Any) -> Result:
    return Result(False, code, message, data)


def _load_cart(conn: Connection, cart_id: int) -> dict[str, Any] | None:
    if isinstance(cart_id, bool) or not isinstance(cart_id, int):
        return None
    row = conn.execute(text("SELECT * FROM carts WHERE cart_id = :c"), {"c": cart_id}).mappings().first()
    return dict(row) if row else None


def _touch(conn: Connection, cart_id: int, now: datetime) -> None:
    """Any cart change bumps the version, which invalidates a previous read-back/confirmation."""
    conn.execute(text("UPDATE carts SET version = version + 1, updated_at = :t WHERE cart_id = :c"),
                 {"t": fmt_ts(now), "c": cart_id})


def validate_quantity(quantity: Any) -> Result | None:
    """Return a failure Result for an unusable quantity, else None."""
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        return _fail("INVALID_QUANTITY", "Quantity must be a whole number of units.", quantity=repr(quantity))
    if quantity <= 0:
        return _fail("INVALID_QUANTITY", "Quantity must be greater than zero.", quantity=quantity)
    return None


def record_unmet_demand(conn: Connection, cart: dict[str, Any], sku_id: str, requested: int,
                        available: int, context: str, now: datetime) -> None:
    """Store the shortfall as a demand signal (never discarded silently)."""
    conn.execute(text(
        "INSERT INTO unmet_demand (cart_id, retailer_id, distributor_id, sku_id, requested_units, "
        "available_units, shortfall_units, context, recorded_at) VALUES "
        "(:c, :r, :d, :s, :req, :av, :sf, :ctx, :t)"),
        {"c": cart["cart_id"], "r": cart["retailer_id"], "d": cart["distributor_id"], "s": sku_id,
         "req": requested, "av": available, "sf": requested - available, "ctx": context, "t": fmt_ts(now)})


def create_cart(retailer_id: str, call_id: int | None = None, engine: Engine | None = None,
                now: datetime | None = None) -> Result:
    """Open an empty cart bound to the retailer's mapped distributor (never changes afterwards)."""
    now = now or utc_now()
    with write_transaction(engine or default_engine()) as conn:
        r = conn.execute(text("SELECT Distributor_ID FROM retailer_master WHERE Retailer_ID = :r"),
                         {"r": retailer_id}).first() if isinstance(retailer_id, str) else None
        if r is None:
            return _fail("UNKNOWN_RETAILER", "Retailer not found.")
        if is_do_not_call(conn, retailer_id):
            return _fail("DO_NOT_CALL", "Retailer is on the do-not-call list; no cart can be created.")
        cur = conn.execute(text(
            "INSERT INTO carts (retailer_id, distributor_id, call_id, status, version, created_at, updated_at) "
            "VALUES (:r, :d, :c, :st, 0, :t, :t)"),
            {"r": retailer_id, "d": r[0], "c": call_id, "st": CART_OPEN, "t": fmt_ts(now)})
        return Result(True, "CART_CREATED", "Cart created.",
                      {"cart_id": cur.lastrowid, "retailer_id": retailer_id, "distributor_id": r[0]})


def _set_item(cart_id: int, sku_id: str, quantity: int, must_exist: bool, engine: Engine | None,
              now: datetime | None) -> Result:
    now = now or utc_now()
    bad = validate_quantity(quantity)
    if bad:
        return bad
    with write_transaction(engine or default_engine()) as conn:
        cart = _load_cart(conn, cart_id)
        if cart is None:
            return _fail("CART_NOT_FOUND", "Cart not found.")
        if cart["status"] != CART_OPEN:
            return _fail("CART_CLOSED", f"Cart is {cart['status']}; it can no longer be changed.")
        product = get_product_by_sku(sku_id, conn=conn)
        if product is None:
            return _fail("UNKNOWN_SKU", f"Unknown SKU {sku_id!r}.")
        existing = conn.execute(text("SELECT quantity_units FROM cart_items WHERE cart_id = :c AND sku_id = :s"),
                                {"c": cart_id, "s": sku_id}).scalar()
        if must_exist and existing is None:
            return _fail("ITEM_NOT_IN_CART", f"{sku_id} is not in the cart; add it first.")
        if quantity < product.moq_units:
            return _fail("BELOW_MOQ", f"Minimum order quantity is {product.moq_units}.",
                         sku_id=sku_id, moq_units=product.moq_units)
        stock = check_stock(cart["distributor_id"], sku_id, conn=conn, now=now)  # mapped distributor ONLY
        if quantity > stock.available_units:
            record_unmet_demand(conn, cart, sku_id, quantity, stock.available_units,
                                "OUT_OF_STOCK" if stock.available_units == 0 else "INSUFFICIENT_STOCK", now)
            code = "OUT_OF_STOCK" if stock.available_units == 0 else "INSUFFICIENT_STOCK"
            return _fail(code, f"Only {stock.available_units} units available; cart unchanged.",
                         sku_id=sku_id, requested_units=quantity, available_units=stock.available_units,
                         unmet_units=quantity - stock.available_units)
        conn.execute(text(
            "INSERT INTO cart_items (cart_id, sku_id, quantity_units) VALUES (:c, :s, :q) "
            "ON CONFLICT(cart_id, sku_id) DO UPDATE SET quantity_units = excluded.quantity_units"),
            {"c": cart_id, "s": sku_id, "q": quantity})  # latest quantity wins
        _touch(conn, cart_id, now)
        return Result(True, "ITEM_REPLACED" if existing is not None else "ITEM_ADDED",
                      "Quantity set." if existing is not None else "Item added.",
                      {"cart_id": cart_id, "sku_id": sku_id, "quantity_units": quantity,
                       "previous_quantity_units": existing, "available_units": stock.available_units})


def add_item(cart_id: int, sku_id: str, quantity: int, engine: Engine | None = None,
             now: datetime | None = None) -> Result:
    """Add a SKU. If the SKU is already in the cart the quantity is REPLACED (latest quantity wins)."""
    return _set_item(cart_id, sku_id, quantity, False, engine, now)


def update_item(cart_id: int, sku_id: str, quantity: int, engine: Engine | None = None,
                now: datetime | None = None) -> Result:
    """Change the quantity of a SKU already in the cart (use remove_item to drop it; 0 is invalid)."""
    return _set_item(cart_id, sku_id, quantity, True, engine, now)


def remove_item(cart_id: int, sku_id: str, engine: Engine | None = None, now: datetime | None = None) -> Result:
    """Remove a SKU from the cart."""
    now = now or utc_now()
    with write_transaction(engine or default_engine()) as conn:
        cart = _load_cart(conn, cart_id)
        if cart is None:
            return _fail("CART_NOT_FOUND", "Cart not found.")
        if cart["status"] != CART_OPEN:
            return _fail("CART_CLOSED", f"Cart is {cart['status']}; it can no longer be changed.")
        n = conn.execute(text("DELETE FROM cart_items WHERE cart_id = :c AND sku_id = :s"),
                         {"c": cart_id, "s": sku_id}).rowcount
        if n == 0:
            return _fail("ITEM_NOT_IN_CART", f"{sku_id} is not in the cart.")
        _touch(conn, cart_id, now)
        return Result(True, "ITEM_REMOVED", "Item removed.", {"cart_id": cart_id, "sku_id": sku_id})


def cancel_cart(cart_id: int, engine: Engine | None = None, now: datetime | None = None) -> Result:
    """Abandon an open cart (no stock was reserved, so nothing to release)."""
    now = now or utc_now()
    with write_transaction(engine or default_engine()) as conn:
        cart = _load_cart(conn, cart_id)
        if cart is None:
            return _fail("CART_NOT_FOUND", "Cart not found.")
        if cart["status"] != CART_OPEN:
            return _fail("CART_CLOSED", f"Cart is {cart['status']}.")
        conn.execute(text("UPDATE carts SET status = :s, updated_at = :t WHERE cart_id = :c"),
                     {"s": CART_CANCELLED, "t": fmt_ts(now), "c": cart_id})
        return Result(True, "CART_CANCELLED", "Cart cancelled.", {"cart_id": cart_id})


def build_lines(conn: Connection, cart_id: int, distributor_id: str, now: datetime) -> list[dict[str, Any]]:
    """Cart lines priced from Distributor_Billing_Price_INR with current stock position."""
    rows = conn.execute(text(
        "SELECT ci.sku_id, ci.quantity_units, p.Product_Name, p.Pack_Size, p.Distributor_Billing_Price_INR, "
        "p.MRP_INR FROM cart_items ci JOIN product_master p ON p.SKU_ID = ci.sku_id "
        "WHERE ci.cart_id = :c ORDER BY ci.sku_id"), {"c": cart_id}).all()
    lines = []
    for sku, qty, name, pack, price, _mrp in rows:  # MRP deliberately ignored
        st = check_stock(distributor_id, sku, conn=conn, now=now)
        unit = money(price)
        lines.append({"sku_id": sku, "product_name": name, "pack_size": pack, "quantity_units": qty,
                      "unit_price_inr": float(unit), "line_value_inr": float(money(unit * qty)),
                      "available_units": st.available_units, "stock_status_label": st.stock_status_label,
                      "snapshot_date": st.snapshot_date})
    return lines


def get_summary(cart_id: int, engine: Engine | None = None, mark_read_back: bool = True,
                now: datetime | None = None) -> Result:
    """Structured cart summary with the total at distributor billing price.

    ``mark_read_back=True`` records that THIS version of the cart was presented to the retailer;
    confirm_order requires that. Any later modification invalidates it.
    """
    now = now or utc_now()
    with write_transaction(engine or default_engine()) as conn:
        cart = _load_cart(conn, cart_id)
        if cart is None:
            return _fail("CART_NOT_FOUND", "Cart not found.")
        lines = build_lines(conn, cart_id, cart["distributor_id"], now)
        total = sum((money(l["line_value_inr"]) for l in lines), Decimal("0.00"))
        unmet = [dict(r) for r in conn.execute(text(
            "SELECT sku_id, requested_units, available_units, shortfall_units, context FROM unmet_demand "
            "WHERE cart_id = :c ORDER BY unmet_id"), {"c": cart_id}).mappings()]
        if mark_read_back and cart["status"] == CART_OPEN:
            conn.execute(text("UPDATE carts SET summary_version = version WHERE cart_id = :c"), {"c": cart_id})
        return Result(True, "SUMMARY", "Cart summary.", {
            "cart_id": cart_id, "retailer_id": cart["retailer_id"], "distributor_id": cart["distributor_id"],
            "status": cart["status"], "lines": lines, "line_count": len(lines),
            "total_units": sum(l["quantity_units"] for l in lines), "order_value_inr": float(total),
            "pricing_basis": "Distributor_Billing_Price_INR", "unmet_demand": unmet,
            "read_back_recorded": bool(mark_read_back and cart["status"] == CART_OPEN)})
