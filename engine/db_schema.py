"""SQLite DDL for the Marico data layer.

Foreign keys mirror only relationships the workbook supports:

* retailer_master.Distributor_ID has NO foreign key: the workbook has no
  distributor master sheet, so there is nothing to reference.
* distributor_inventory.Distributor_ID likewise has no foreign key.
* retailer_master.Distributor_ID and distributor_inventory.Distributor_ID are
  joined by value only; ``scripts/data_quality.py`` audits that join.
"""
from __future__ import annotations

from config.settings import README_TABLE, RESERVATION_STATUSES

_STATUS_LIST = ", ".join(f"'{s}'" for s in RESERVATION_STATUSES)

SCHEMA_STATEMENTS: tuple[str, ...] = (
    f"""CREATE TABLE IF NOT EXISTS {README_TABLE} (
        row_id INTEGER PRIMARY KEY,
        key    TEXT,
        value  TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS retailer_master (
        Retailer_ID TEXT PRIMARY KEY,
        Retailer_Name TEXT,
        City TEXT,
        State TEXT,
        Preferred_Language TEXT,
        Outlet_Type TEXT,
        Retailer_Segment TEXT,
        Distributor_ID TEXT NOT NULL,
        Synthetic_Contact_ID TEXT,
        Estimated_Monthly_Sales_INR REAL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_retailer_distributor ON retailer_master(Distributor_ID)",
    """CREATE TABLE IF NOT EXISTS product_master (
        SKU_ID TEXT PRIMARY KEY,
        Brand TEXT,
        Product_Name TEXT,
        Pack_Size TEXT,
        Category TEXT,
        MRP_INR REAL,
        Distributor_Billing_Price_INR REAL,
        Selling_Unit TEXT,
        MOQ_Units INTEGER
    )""",
    """CREATE TABLE IF NOT EXISTS purchase_history (
        Transaction_ID TEXT PRIMARY KEY,
        Retailer_ID TEXT NOT NULL REFERENCES retailer_master(Retailer_ID),
        SKU_ID TEXT NOT NULL REFERENCES product_master(SKU_ID),
        Order_Date TEXT,
        Last_Order_Quantity_Units INTEGER,
        Previous_Order_Quantity_Units INTEGER,
        Average_Monthly_Quantity_Units INTEGER,
        Days_Since_Last_Order INTEGER
    )""",
    "CREATE INDEX IF NOT EXISTS ix_purchase_retailer_sku ON purchase_history(Retailer_ID, SKU_ID)",
    "CREATE INDEX IF NOT EXISTS ix_purchase_sku ON purchase_history(SKU_ID)",
    "CREATE INDEX IF NOT EXISTS ix_purchase_date ON purchase_history(Order_Date)",
    """CREATE TABLE IF NOT EXISTS distributor_inventory (
        Distributor_ID TEXT NOT NULL,
        SKU_ID TEXT NOT NULL REFERENCES product_master(SKU_ID),
        Available_Stock_Units INTEGER,
        Stock_Status TEXT,
        Last_Updated TEXT,
        PRIMARY KEY (Distributor_ID, SKU_ID)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_inventory_sku ON distributor_inventory(SKU_ID)",
    """CREATE TABLE IF NOT EXISTS retailer_preferences (
        Retailer_ID TEXT PRIMARY KEY REFERENCES retailer_master(Retailer_ID),
        Preferred_Calling_Window TEXT,
        Preferred_Language TEXT,
        Preferred_Brands TEXT,
        Purchase_Frequency_Days INTEGER,
        Typical_Order_Value_INR REAL,
        Cross_Sell_Opportunity TEXT,
        Do_Not_Call_Flag TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_prefs_dnc ON retailer_preferences(Do_Not_Call_Flag)",
    """CREATE TABLE IF NOT EXISTS call_scenarios (
        Scenario_ID TEXT PRIMARY KEY,
        Scenario_Name TEXT,
        Retailer_Statement_or_Setup TEXT,
        Expected_Agent_Behaviour TEXT,
        Pass_Criteria TEXT
    )""",
    # Not loaded from the workbook: populated later by stock-reservation logic.
    f"""CREATE TABLE IF NOT EXISTS inventory_reservations (
        reservation_id INTEGER PRIMARY KEY AUTOINCREMENT,
        distributor_id TEXT NOT NULL,
        sku_id TEXT NOT NULL,
        retailer_id TEXT REFERENCES retailer_master(Retailer_ID),
        quantity_units INTEGER NOT NULL CHECK (quantity_units > 0),
        status TEXT NOT NULL DEFAULT 'HELD' CHECK (status IN ({_STATUS_LIST})),
        order_ref TEXT,
        created_at TEXT NOT NULL,
        expires_at TEXT,
        FOREIGN KEY (distributor_id, sku_id)
            REFERENCES distributor_inventory(Distributor_ID, SKU_ID)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_resv_stock ON inventory_reservations(distributor_id, sku_id, status)",
    "CREATE INDEX IF NOT EXISTS ix_resv_retailer ON inventory_reservations(retailer_id)",
)
