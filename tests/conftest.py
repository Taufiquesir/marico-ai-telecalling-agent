"""Shared fixtures: every test gets its own isolated SQLite file loaded from the real workbook."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from config.settings import WORKBOOK_PATH
from engine.db import get_engine
from engine.ops_schema import ensure_schema
from scripts.load_data import load_workbook_to_db

RETAILER = "R002"        # D001, not DNC, window 17:00-19:00, 10 history SKUs
OTHER_RETAILER = "R011"  # D002
DNC_RETAILER = "R001"    # Do_Not_Call_Flag = Yes in the workbook
SKU = "P001"             # Parachute Coconut Oil 500 ml, billing 176, MRP 220


@pytest.fixture(scope="session")
def template_db(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("template") / "template.db"
    eng = get_engine(f"sqlite:///{path}")
    load_workbook_to_db(WORKBOOK_PATH, engine=eng)
    ensure_schema(eng)
    eng.dispose()
    return path


@pytest.fixture()
def engine(template_db, tmp_path) -> Engine:
    """Fresh copy of the loaded database for each test (isolated; never the real DB)."""
    dst = tmp_path / "test.db"
    shutil.copy(template_db, dst)
    eng = get_engine(f"sqlite:///{dst}")
    yield eng
    eng.dispose()


def set_stock(engine: Engine, distributor: str, sku: str, units: int) -> None:
    with engine.begin() as c:
        c.execute(text("UPDATE distributor_inventory SET Available_Stock_Units = :u "
                       "WHERE Distributor_ID = :d AND SKU_ID = :s"), {"u": units, "d": distributor, "s": sku})


def scalar(engine: Engine, sql: str, **params):
    with engine.connect() as c:
        return c.execute(text(sql), params).scalar_one()
