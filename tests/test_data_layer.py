"""Phase 0 tests: ingestion, schema, relationships, audit and idempotency.

All tests use temporary databases; the real data/processed/marico.db is untouched.
"""
from __future__ import annotations

import hashlib
import shutil
from datetime import date
from pathlib import Path

import openpyxl
import pytest
from sqlalchemy import Engine, text

from config.settings import AS_OF_DATE, DATABASE_URL, SHEET_SPECS, WORKBOOK_PATH
from engine.data_io import DataValidationError, read_workbook
from engine.db import get_dnc_retailers, get_engine
from scripts.data_quality import run_audit
from scripts.load_data import load_workbook_to_db

EXPECTED_ROWS = {"retailer_master": 100, "product_master": 20, "purchase_history": 1000,
                 "distributor_inventory": 200, "retailer_preferences": 100, "call_scenarios": 19}
ID_COLUMNS = {"retailer_master": ["Retailer_ID", "Distributor_ID"], "product_master": ["SKU_ID"],
              "purchase_history": ["Transaction_ID", "Retailer_ID", "SKU_ID"],
              "distributor_inventory": ["Distributor_ID", "SKU_ID"],
              "retailer_preferences": ["Retailer_ID"], "call_scenarios": ["Scenario_ID"]}


def scalar(engine: Engine, sql: str, **params):
    with engine.connect() as c:
        return c.execute(text(sql), params).scalar_one()


def make_engine(tmp: Path, name: str = "t.db") -> Engine:
    return get_engine(f"sqlite:///{tmp / name}")


def mutated_workbook(tmp: Path, sheet: str, row: int, column: str, value) -> Path:
    """Copy the workbook and change one cell (the original is never touched)."""
    dst = tmp / "mutated.xlsx"
    shutil.copy(WORKBOOK_PATH, dst)
    wb = openpyxl.load_workbook(dst)
    ws = wb[sheet]
    col = [c.value for c in ws[1]].index(column) + 1
    ws.cell(row=row, column=col, value=value)
    wb.save(dst)
    return dst


@pytest.fixture(scope="module")
def loaded(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("db")
    engine = make_engine(tmp)
    summary = load_workbook_to_db(WORKBOOK_PATH, engine=engine)
    return engine, summary


# 1 + 2 ---------------------------------------------------------------
def test_all_seven_sheets_load(loaded):
    engine, summary = loaded
    assert set(summary.loaded_rows) == {"readme", *EXPECTED_ROWS}
    assert scalar(engine, "SELECT COUNT(*) FROM readme") == 10


@pytest.mark.parametrize("table,expected", EXPECTED_ROWS.items())
def test_row_counts_match_workbook(loaded, table, expected):
    """Counts are compared against openpyxl read independently of the loader."""
    engine, _ = loaded
    sheet = next(s.sheet for s in SHEET_SPECS.values() if s.table == table)
    ws = openpyxl.load_workbook(WORKBOOK_PATH, read_only=True)[sheet]
    independent = sum(1 for r in ws.iter_rows(min_row=2, values_only=True) if any(v is not None for v in r))
    assert independent == expected
    assert scalar(engine, f"SELECT COUNT(*) FROM {table}") == expected


# 3 --------------------------------------------------------------------
@pytest.mark.parametrize("table,cols", ID_COLUMNS.items())
def test_ids_remain_strings(loaded, table, cols):
    engine, _ = loaded
    for col in cols:
        assert scalar(engine, f"SELECT COUNT(*) FROM {table} WHERE typeof({col}) != 'text'") == 0


def test_numeric_columns_have_numeric_storage(loaded):
    engine, _ = loaded
    assert scalar(engine, "SELECT COUNT(*) FROM purchase_history "
                          "WHERE typeof(Last_Order_Quantity_Units) != 'integer'") == 0
    assert scalar(engine, "SELECT COUNT(*) FROM product_master "
                          "WHERE typeof(MRP_INR) NOT IN ('real','integer')") == 0


# 4 --------------------------------------------------------------------
def test_dates_normalized_and_parseable(loaded):
    engine, _ = loaded
    with engine.connect() as c:
        dates = [r[0] for r in c.execute(text("SELECT Order_Date FROM purchase_history"))]
        dates += [r[0] for r in c.execute(text("SELECT Last_Updated FROM distributor_inventory"))]
    assert all(date.fromisoformat(d) for d in dates)  # raises on bad format
    assert max(dates) <= AS_OF_DATE.isoformat()
    assert scalar(engine, "SELECT MAX(Last_Updated) FROM distributor_inventory") == "2026-11-20"


def test_days_since_matches_as_of_date(loaded):
    engine, _ = loaded
    bad = scalar(engine, "SELECT COUNT(*) FROM purchase_history WHERE Days_Since_Last_Order != "
                         "CAST(julianday(:d) - julianday(Order_Date) AS INTEGER)", d=AS_OF_DATE.isoformat())
    assert bad == 0


# 5 --------------------------------------------------------------------
def test_foreign_keys_valid(loaded):
    engine, _ = loaded
    with engine.connect() as c:
        assert c.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
        assert c.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_declared_foreign_keys_are_only_the_supported_ones(loaded):
    engine, _ = loaded
    expected = {("purchase_history", "Retailer_ID", "retailer_master"),
                ("purchase_history", "SKU_ID", "product_master"),
                ("distributor_inventory", "SKU_ID", "product_master"),
                ("retailer_preferences", "Retailer_ID", "retailer_master"),
                ("inventory_reservations", "retailer_id", "retailer_master"),
                ("inventory_reservations", "distributor_id", "distributor_inventory"),
                ("inventory_reservations", "sku_id", "distributor_inventory")}
    actual = set()
    with engine.connect() as c:
        for t in [*EXPECTED_ROWS, "inventory_reservations"]:
            for fk in c.exec_driver_sql(f"PRAGMA foreign_key_list({t})"):
                actual.add((t, fk[3], fk[2]))
    assert actual == expected  # notably NO FK on Distributor_ID of retailer_master


def test_every_retailer_distributor_has_inventory(loaded):
    engine, _ = loaded
    assert scalar(engine, "SELECT COUNT(*) FROM retailer_master r WHERE NOT EXISTS "
                          "(SELECT 1 FROM distributor_inventory i WHERE i.Distributor_ID = r.Distributor_ID)") == 0


def test_foreign_key_is_actually_enforced(loaded):
    engine, _ = loaded
    with pytest.raises(Exception, match="FOREIGN KEY"):
        with engine.begin() as c:
            c.exec_driver_sql("INSERT INTO purchase_history (Transaction_ID, Retailer_ID, SKU_ID) "
                              "VALUES ('TX', 'R999', 'P001')")


# 6 --------------------------------------------------------------------
def test_inventory_reservations_table_usable(loaded):
    engine, _ = loaded
    cols = {r[1] for r in engine.connect().exec_driver_sql("PRAGMA table_info(inventory_reservations)")}
    assert {"reservation_id", "distributor_id", "sku_id", "quantity_units", "status"} <= cols
    assert scalar(engine, "SELECT COUNT(*) FROM inventory_reservations") == 0
    with pytest.raises(Exception):  # reservation for non-existent stock row is rejected
        with engine.begin() as c:
            c.exec_driver_sql("INSERT INTO inventory_reservations (distributor_id, sku_id, quantity_units, created_at)"
                              " VALUES ('D999','P001',1,'2026-11-20')")


# 7 --------------------------------------------------------------------
def test_dnc_retailers_identified(loaded):
    engine, _ = loaded
    assert get_dnc_retailers(engine) == ["R001", "R025", "R082"]


# 8 --------------------------------------------------------------------
def test_audit_clean_on_real_workbook_reports_known_findings():
    report = run_audit(read_workbook(WORKBOOK_PATH), WORKBOOK_PATH)
    by_id = {c["id"]: c for c in report["checks"]}
    assert report["summary"]["failed_errors"] == 0
    assert by_id["DQ10"]["details"]["actual_call_scenarios"] == 19
    assert by_id["DQ10"]["issue_count"] == 2  # README overstates inventory (100) and scenarios (20)
    assert by_id["DQ08b"]["issue_count"] == 3


def test_audit_detects_injected_problems():
    frames = read_workbook(WORKBOOK_PATH)
    ph, inv, pref = frames["Purchase_History"], frames["Distributor_Inventory"], frames["Retailer_Preferences"]
    ph.loc[0, "Retailer_ID"] = "R999"                      # orphan retailer
    ph.loc[1, "SKU_ID"] = "P999"                           # orphan SKU
    ph.loc[2, "Order_Date"] = "2026-13-45"                 # invalid date
    ph.loc[3, "Last_Order_Quantity_Units"] = -5            # negative quantity
    ph.loc[4, "Transaction_ID"] = ph.loc[5, "Transaction_ID"]  # duplicate PK
    frames["Product_Master"].loc[0, "Distributor_Billing_Price_INR"] = -1
    pref.loc[0, "Do_Not_Call_Flag"] = "Maybe"              # invalid DNC
    inv.loc[0, "Stock_Status"] = "Out of stock"            # contradicts positive quantity
    inv.loc[1, "Distributor_ID"], inv.loc[1, "SKU_ID"] = inv.loc[2, "Distributor_ID"], inv.loc[2, "SKU_ID"]
    frames["Retailer_Master"].loc[0, "City"] = None        # missing value
    by_id = {c["id"]: c for c in run_audit(frames)["checks"]}
    for cid in ["DQ02", "DQ03", "DQ04a", "DQ05a", "DQ05b", "DQ06a", "DQ07b", "DQ07d", "DQ08a", "DQ09b"]:
        assert by_id[cid]["status"] == "fail", cid


def test_audit_flags_structural_problem():
    frames = read_workbook(WORKBOOK_PATH)
    frames["Product_Master"] = frames["Product_Master"].drop(columns=["MOQ_Units"])
    report = run_audit(frames)
    assert report["checks"][0]["status"] == "fail"


def test_loader_rejects_invalid_values_and_writes_nothing(tmp_path):
    engine = make_engine(tmp_path)
    bad = mutated_workbook(tmp_path, "Purchase_History", 2, "Order_Date", "not-a-date")
    with pytest.raises(DataValidationError) as exc:
        load_workbook_to_db(bad, engine=engine)
    assert any(i["column"] == "Order_Date" and i["row"] == 2 for i in exc.value.issues)
    assert scalar(engine, "SELECT COUNT(*) FROM sqlite_master WHERE type='table'") == 0


def test_loader_rejects_non_numeric_quantity(tmp_path):
    bad = mutated_workbook(tmp_path, "Purchase_History", 3, "Last_Order_Quantity_Units", "five")
    with pytest.raises(DataValidationError):
        load_workbook_to_db(bad, engine=make_engine(tmp_path))


def test_failed_import_rolls_back_atomically(tmp_path):
    """Orphan FK only surfaces at the end of the load; earlier inserts must vanish."""
    engine = make_engine(tmp_path)
    bad = mutated_workbook(tmp_path, "Purchase_History", 2, "Retailer_ID", "R999")
    with pytest.raises(DataValidationError, match="foreign key"):
        load_workbook_to_db(bad, engine=engine)
    assert scalar(engine, "SELECT COUNT(*) FROM sqlite_master WHERE type='table'") == 0


def test_failed_reload_keeps_previous_good_data(tmp_path):
    engine = make_engine(tmp_path)
    load_workbook_to_db(WORKBOOK_PATH, engine=engine)
    bad = mutated_workbook(tmp_path, "Purchase_History", 2, "Retailer_ID", "R999")
    with pytest.raises(DataValidationError):
        load_workbook_to_db(bad, engine=engine)
    assert scalar(engine, "SELECT COUNT(*) FROM purchase_history") == 1000
    assert scalar(engine, "SELECT COUNT(*) FROM retailer_master") == 100


# 9 --------------------------------------------------------------------
def test_running_ingestion_twice_creates_no_duplicates(tmp_path):
    engine = make_engine(tmp_path)
    first = load_workbook_to_db(WORKBOOK_PATH, engine=engine)
    second = load_workbook_to_db(WORKBOOK_PATH, engine=engine)
    assert first.loaded_rows == second.loaded_rows
    for table, n in EXPECTED_ROWS.items():
        assert scalar(engine, f"SELECT COUNT(*) FROM {table}") == n
    assert scalar(engine, "SELECT COUNT(*) FROM readme") == 10


def test_reload_preserves_existing_reservations(tmp_path):
    engine = make_engine(tmp_path)
    load_workbook_to_db(WORKBOOK_PATH, engine=engine)
    with engine.begin() as c:
        c.exec_driver_sql("INSERT INTO inventory_reservations (distributor_id, sku_id, retailer_id, "
                          "quantity_units, created_at) VALUES ('D001','P001','R002',3,'2026-11-20')")
    load_workbook_to_db(WORKBOOK_PATH, engine=engine)
    assert scalar(engine, "SELECT COUNT(*) FROM inventory_reservations") == 1


def test_source_workbook_is_not_modified(tmp_path):
    before = hashlib.sha256(WORKBOOK_PATH.read_bytes()).hexdigest()
    load_workbook_to_db(WORKBOOK_PATH, engine=make_engine(tmp_path))
    run_audit(read_workbook(WORKBOOK_PATH), WORKBOOK_PATH)
    assert hashlib.sha256(WORKBOOK_PATH.read_bytes()).hexdigest() == before


def test_default_database_url_is_local_sqlite():
    assert DATABASE_URL.startswith("sqlite:///")
