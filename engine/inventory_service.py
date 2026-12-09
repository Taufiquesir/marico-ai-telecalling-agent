"""Module 4 - Inventory service: stock = snapshot - active reservations, per distributor only."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, Engine, text

from config.business_rules import RESERVATION_CONFIRMED, RESERVATION_HELD, RESERVATION_RELEASED
from engine.clock import fmt_ts, utc_now
from engine.db import connection_scope, write_transaction, default_engine

_STOCK_SQL = text(f"""
SELECT i.Available_Stock_Units, i.Stock_Status, i.Last_Updated,
  COALESCE((SELECT SUM(r.quantity_units) FROM inventory_reservations r
            WHERE r.distributor_id = i.Distributor_ID AND r.sku_id = i.SKU_ID
              AND (r.status = '{RESERVATION_CONFIRMED}'
                   OR (r.status = '{RESERVATION_HELD}' AND (r.expires_at IS NULL OR r.expires_at > :now)))), 0)
FROM distributor_inventory i WHERE i.Distributor_ID = :d AND i.SKU_ID = :s
""")


@dataclass(frozen=True)
class StockCheck:
    """Stock position of one SKU at ONE distributor."""

    distributor_id: str
    sku_id: str
    exists: bool            # is there an inventory row for this distributor+SKU?
    snapshot_units: int     # Available_Stock_Units from the workbook snapshot
    reserved_units: int     # active reservations (CONFIRMED + unexpired HELD)
    available_units: int    # snapshot - reserved, never below 0
    in_stock: bool
    stock_status_label: str | None  # informational only; quantities decide, not labels
    snapshot_date: str | None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class InsufficientStockError(Exception):
    """Raised inside a transaction when a reservation cannot be satisfied (forces rollback)."""

    def __init__(self, shortages: list[dict[str, Any]]) -> None:
        self.shortages = shortages
        super().__init__(f"insufficient stock: {shortages}")


def check_stock(distributor_id: str, sku_id: str, engine: Engine | None = None,
                conn: Connection | None = None, now: datetime | None = None) -> StockCheck:
    """Full stock position. Looks ONLY at (distributor_id, sku_id) - never at another distributor."""
    with connection_scope(engine, conn) as c:
        row = c.execute(_STOCK_SQL, {"d": distributor_id, "s": sku_id, "now": fmt_ts(now or utc_now())}).first()
    if row is None:
        return StockCheck(distributor_id, sku_id, False, 0, 0, 0, False, None, None)
    snap, label, updated, reserved = int(row[0] or 0), row[1], row[2], int(row[3])
    avail = max(0, snap - reserved)
    return StockCheck(distributor_id, sku_id, True, snap, reserved, avail, avail > 0, label, updated)


def get_available_stock(distributor_id: str, sku_id: str, engine: Engine | None = None,
                        conn: Connection | None = None, now: datetime | None = None) -> int:
    """Units that can still be promised: snapshot minus active reservations (0 if no inventory row)."""
    return check_stock(distributor_id, sku_id, engine, conn, now).available_units


def reserve_stock(conn: Connection, distributor_id: str, retailer_id: str,
                  lines: list[tuple[str, int]], order_ref: str, now: datetime) -> list[int]:
    """Reserve every line or none. MUST run inside a write_transaction (BEGIN IMMEDIATE).

    Availability is re-read under the write lock, so two callers can never both take the last unit.
    Raises InsufficientStockError (caller's transaction then rolls back everything).
    """
    shortages = []
    for sku, qty in lines:
        st = check_stock(distributor_id, sku, conn=conn, now=now)
        if qty > st.available_units:
            shortages.append({"sku_id": sku, "requested_units": qty, "available_units": st.available_units})
    if shortages:
        raise InsufficientStockError(shortages)
    ids = []
    for sku, qty in lines:
        cur = conn.execute(text(
            "INSERT INTO inventory_reservations (distributor_id, sku_id, retailer_id, quantity_units, "
            "status, order_ref, created_at) VALUES (:d, :s, :r, :q, :st, :o, :t)"),
            {"d": distributor_id, "s": sku, "r": retailer_id, "q": qty, "st": RESERVATION_CONFIRMED,
             "o": order_ref, "t": fmt_ts(now)})
        ids.append(cur.lastrowid)
    return ids


def release_reservations(order_ref: str, engine: Engine | None = None) -> int:
    """Release all reservations of an order (stock becomes available again). Returns rows changed."""
    with write_transaction(engine or default_engine()) as conn:
        return conn.execute(text(
            "UPDATE inventory_reservations SET status = :rel WHERE order_ref = :o AND status = :c"),
            {"rel": RESERVATION_RELEASED, "o": order_ref, "c": RESERVATION_CONFIRMED}).rowcount
