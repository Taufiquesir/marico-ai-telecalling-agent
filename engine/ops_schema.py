"""Phase 1 operational tables (carts, orders, calls, callbacks, ...).

These tables are NOT touched by the Phase 0 loader, so re-importing the workbook never
erases operational history. They only reference imported tables where the data supports it.
"""
from __future__ import annotations

from sqlalchemy import Engine

from config.business_rules import CALL_OUTCOMES, COMPLAINT_CATEGORIES, ESCALATION_SOURCES
from engine.db_schema import SCHEMA_STATEMENTS

_q = lambda vals: ", ".join(f"'{v}'" for v in vals)  # noqa: E731  (constants, not user input)

OPS_STATEMENTS: tuple[str, ...] = (
    f"""CREATE TABLE IF NOT EXISTS calls (
        call_id INTEGER PRIMARY KEY AUTOINCREMENT,
        retailer_id TEXT NOT NULL REFERENCES retailer_master(Retailer_ID),
        started_at TEXT NOT NULL,
        ended_at TEXT,
        outcome TEXT CHECK (outcome IS NULL OR outcome IN ({_q(CALL_OUTCOMES)})),
        identity_verified INTEGER NOT NULL DEFAULT 0 CHECK (identity_verified IN (0, 1)),
        identity_verified_at TEXT,
        notes TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_calls_retailer ON calls(retailer_id, started_at)",
    """CREATE TABLE IF NOT EXISTS dnc_registry (
        retailer_id TEXT PRIMARY KEY REFERENCES retailer_master(Retailer_ID),
        reason TEXT, call_id INTEGER, recorded_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS carts (
        cart_id INTEGER PRIMARY KEY AUTOINCREMENT,
        retailer_id TEXT NOT NULL REFERENCES retailer_master(Retailer_ID),
        distributor_id TEXT NOT NULL,
        call_id INTEGER REFERENCES calls(call_id),
        status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CONFIRMED', 'CANCELLED')),
        version INTEGER NOT NULL DEFAULT 0,
        summary_version INTEGER,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS cart_items (
        cart_id INTEGER NOT NULL REFERENCES carts(cart_id),
        sku_id TEXT NOT NULL REFERENCES product_master(SKU_ID),
        quantity_units INTEGER NOT NULL CHECK (quantity_units > 0),
        PRIMARY KEY (cart_id, sku_id)
    )""",
    """CREATE TABLE IF NOT EXISTS unmet_demand (
        unmet_id INTEGER PRIMARY KEY AUTOINCREMENT,
        cart_id INTEGER REFERENCES carts(cart_id),
        retailer_id TEXT NOT NULL REFERENCES retailer_master(Retailer_ID),
        distributor_id TEXT NOT NULL,
        sku_id TEXT NOT NULL REFERENCES product_master(SKU_ID),
        requested_units INTEGER NOT NULL,
        available_units INTEGER NOT NULL,
        shortfall_units INTEGER NOT NULL,
        context TEXT NOT NULL,
        recorded_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_unmet_cart ON unmet_demand(cart_id)",
    """CREATE TABLE IF NOT EXISTS orders (
        order_id TEXT PRIMARY KEY,
        cart_id INTEGER NOT NULL UNIQUE REFERENCES carts(cart_id),
        retailer_id TEXT NOT NULL REFERENCES retailer_master(Retailer_ID),
        distributor_id TEXT NOT NULL,
        order_value_inr REAL NOT NULL,
        confirmed_at TEXT NOT NULL,
        confirmation_utterance TEXT,
        inventory_snapshot_date TEXT,
        order_json TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS order_lines (
        order_id TEXT NOT NULL REFERENCES orders(order_id),
        sku_id TEXT NOT NULL REFERENCES product_master(SKU_ID),
        quantity_units INTEGER NOT NULL CHECK (quantity_units > 0),
        unit_price_inr REAL NOT NULL,
        line_value_inr REAL NOT NULL,
        PRIMARY KEY (order_id, sku_id)
    )""",
    """CREATE TABLE IF NOT EXISTS callbacks (
        callback_id INTEGER PRIMARY KEY AUTOINCREMENT,
        retailer_id TEXT NOT NULL REFERENCES retailer_master(Retailer_ID),
        call_id INTEGER REFERENCES calls(call_id),
        requested_for TEXT NOT NULL,
        reason TEXT,
        status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'DONE', 'CANCELLED')),
        created_at TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'RETAILER_REQUESTED'
    )""",
    "CREATE INDEX IF NOT EXISTS ix_callbacks_retailer ON callbacks(retailer_id, status)",
    f"""CREATE TABLE IF NOT EXISTS complaints (
        complaint_id INTEGER PRIMARY KEY AUTOINCREMENT,
        retailer_id TEXT NOT NULL REFERENCES retailer_master(Retailer_ID),
        call_id INTEGER REFERENCES calls(call_id),
        category TEXT NOT NULL CHECK (category IN ({_q(COMPLAINT_CATEGORIES)})),
        description TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'RESOLVED')),
        created_at TEXT NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS escalations (
        escalation_id INTEGER PRIMARY KEY AUTOINCREMENT,
        retailer_id TEXT NOT NULL REFERENCES retailer_master(Retailer_ID),
        call_id INTEGER REFERENCES calls(call_id),
        complaint_id INTEGER REFERENCES complaints(complaint_id),
        source TEXT NOT NULL CHECK (source IN ({_q(ESCALATION_SOURCES)})),
        reason TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_escalations_retailer ON escalations(retailer_id, status)",
    """CREATE TABLE IF NOT EXISTS market_insights (
        insight_id INTEGER PRIMARY KEY AUTOINCREMENT,
        retailer_id TEXT NOT NULL REFERENCES retailer_master(Retailer_ID),
        call_id INTEGER REFERENCES calls(call_id),
        insight_type TEXT NOT NULL,
        text TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
)


def ensure_schema(engine: Engine) -> None:
    """Create every table (Phase 0 + Phase 1) that does not exist yet. Idempotent."""
    with engine.begin() as conn:
        for stmt in (*SCHEMA_STATEMENTS, *OPS_STATEMENTS):
            conn.exec_driver_sql(stmt)
        # Migration: databases created before `kind` existed.
        cols = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(callbacks)")}
        if "kind" not in cols:
            conn.exec_driver_sql(
                "ALTER TABLE callbacks ADD COLUMN kind TEXT NOT NULL DEFAULT 'RETAILER_REQUESTED'")
