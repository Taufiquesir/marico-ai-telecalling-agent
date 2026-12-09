"""Phase 1 tests: retailer service, product search, quantity parser, inventory."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from config.settings import WORKBOOK_PATH
from engine.inventory_service import check_stock, get_available_stock, release_reservations, reserve_stock
from engine.operations import set_do_not_call, start_call
from engine.product_service import get_product_by_sku, search_products
from engine.quantity_parser import NEEDS_CLARIFICATION, OK, REJECTED, parse_quantity
from engine.retailer_service import get_retailer_context, names_match, verify_identity
from engine.db import write_transaction
from scripts.load_data import load_workbook_to_db
from tests.conftest import DNC_RETAILER, OTHER_RETAILER, RETAILER, SKU, scalar, set_stock


# ------------------------------------------------------------ retailer service
def test_unknown_retailer_is_handled_safely(engine):
    ctx = get_retailer_context("R999", engine=engine)
    assert not ctx.found and not ctx.callable
    assert ctx.purchase_history is None and ctx.retailer_name is None
    assert verify_identity("R999", "Anyone", engine=engine).status == "UNKNOWN_RETAILER"
    assert start_call("R999", engine=engine).code == "UNKNOWN_RETAILER"


@pytest.mark.parametrize("bad_id", ["r002", " R002", "R002 ", "R02", "R0002", "", None, 2])
def test_retailer_ids_match_exactly(engine, bad_id):
    assert not get_retailer_context(bad_id, engine=engine).found


def test_purchase_history_hidden_until_identity_verified(engine):
    assert get_retailer_context(RETAILER, engine=engine).purchase_history is None
    call = start_call(RETAILER, engine=engine).data["call_id"]
    ctx = get_retailer_context(RETAILER, call_id=call, engine=engine)
    assert ctx.found and not ctx.identity_verified
    assert ctx.purchase_history is None and ctx.preferences is None and ctx.profile is None
    assert verify_identity(RETAILER, "Modern Kirana", call_id=call, engine=engine).verified
    ctx = get_retailer_context(RETAILER, call_id=call, engine=engine)
    assert ctx.identity_verified and len(ctx.purchase_history) == 10
    assert ctx.distributor_id == "D001" and ctx.preferences["Purchase_Frequency_Days"] == 27


def test_wrong_identity_does_not_unlock_history(engine):
    call = start_call(RETAILER, engine=engine).data["call_id"]
    res = verify_identity(RETAILER, "Gupta Traders", call_id=call, engine=engine)
    assert not res.verified and res.status == "NAME_MISMATCH"
    assert "Modern" not in res.message  # no disclosure
    ctx = get_retailer_context(RETAILER, call_id=call, engine=engine)
    assert ctx.purchase_history is None


def test_verification_cannot_be_borrowed_from_another_retailers_call(engine):
    call = start_call(OTHER_RETAILER, engine=engine).data["call_id"]
    res = verify_identity(RETAILER, "Modern Kirana", call_id=call, engine=engine)
    assert res.status == "CALL_MISMATCH" and not res.verified
    assert get_retailer_context(RETAILER, call_id=call, engine=engine).purchase_history is None


@pytest.mark.parametrize("stated,actual,expected", [
    ("Sharma ji", "Sharma Traders", True), ("sharma traders", "Sharma Traders", True),
    ("SHARMA", "Sharma Traders", True), ("Gupta Traders", "Sharma Traders", False),
    ("Traders", "Sharma Traders", False), ("ji", "Sharma Traders", False), ("", "Sharma Traders", False),
    ("Sharma Gupta", "Sharma Traders", False), ("Mahalaxmi Daily Needs", "Mahalaxmi Daily Needs", True)])
def test_names_match(stated, actual, expected):
    assert names_match(stated, actual) is expected


def test_dnc_retailer_identified_and_blocked(engine):
    ctx = get_retailer_context(DNC_RETAILER, engine=engine)
    assert ctx.found and ctx.do_not_call and not ctx.callable
    assert start_call(DNC_RETAILER, engine=engine).code == "DO_NOT_CALL"
    assert not get_retailer_context(RETAILER, engine=engine).do_not_call


def test_live_dnc_survives_workbook_reimport(engine):
    assert set_do_not_call(RETAILER, "retailer asked", engine=engine).ok
    assert get_retailer_context(RETAILER, engine=engine).do_not_call
    load_workbook_to_db(WORKBOOK_PATH, engine=engine)  # Phase 0 reload overwrites imported tables
    assert get_retailer_context(RETAILER, engine=engine).do_not_call


# ------------------------------------------------------------ product service
def test_get_product_by_sku(engine):
    p = get_product_by_sku("P001", engine)
    assert (p.brand, p.pack_size, p.billing_price_inr, p.mrp_inr) == ("Parachute", "500 ml", 176.0, 220.0)
    assert get_product_by_sku("p001", engine) is None and get_product_by_sku("P999", engine) is None


def test_search_exact_pack_size(engine):
    r = search_products("Parachute 500 ml", engine)
    assert r.status == "MATCH" and r.product.sku_id == "P001"
    assert search_products("parachute 500ml", engine).product.sku_id == "P001"


def test_search_relative_size_returns_candidates_not_a_guess(engine):
    r = search_products("Parachute chhota", engine)
    assert r.status == "AMBIGUOUS" and r.requires_confirmation
    assert {p.sku_id for p in r.candidates} >= {"P002", "P004", "P005"}
    assert r.product is None  # never picks one


def test_search_hindi_alias_is_ambiguous(engine):
    r = search_products("Nariyal tel", engine)
    assert r.status == "AMBIGUOUS"
    assert {p.sku_id for p in r.candidates} == {"P001", "P002", "P003", "P004", "P005", "P017", "P018"}


def test_search_saffola_bada_spans_oil_and_oats(engine):
    r = search_products("Saffola ka bada", engine)
    assert r.status == "AMBIGUOUS" and {p.sku_id for p in r.candidates} == {"P007", "P010"}


def test_search_brand_and_name_variants(engine):
    assert search_products("Saffola Gold 1 litre", engine).product.sku_id == "P006"
    assert {p.sku_id for p in search_products("Saffola Gold", engine).candidates} == {"P006", "P007"}
    assert search_products("Nihar bada", engine).product.sku_id == "P018"
    assert search_products("P003", engine).product.sku_id == "P003"
    assert search_products("setwet deo", engine).product.sku_id == "P015"


@pytest.mark.parametrize("q", ["", "   ", "xyzzy", "Parachute 5 litre"])
def test_search_no_match(engine, q):
    assert search_products(q, engine).status == "NO_MATCH"


# ------------------------------------------------------------ quantity parser
@pytest.mark.parametrize("text_,expected", [
    ("10", 10), ("15", 15), ("20", 20), ("das", 10), ("pandrah", 15), ("bees", 20), ("1 dozen", 12),
    ("ek dozen", 12), ("dedh dozen", 18), ("dhai sau", 250), ("do dozen", 24), ("15 pieces", 15), ("twelve", 12)])
def test_quantity_ok(text_, expected):
    r = parse_quantity(text_)
    assert r.status == OK and r.quantity == expected


def test_relative_to_last_time():
    assert parse_quantity("double of last time", last_quantity=12).quantity == 24
    assert parse_quantity("same as last time", last_quantity=12).quantity == 12
    assert parse_quantity("same as last time").status == NEEDS_CLARIFICATION  # no history known


def test_relative_quantity_uses_purchase_history(engine):
    with engine.connect() as c:
        sku, last = c.execute(text("SELECT SKU_ID, Last_Order_Quantity_Units FROM purchase_history "
                                   "WHERE Retailer_ID = :r ORDER BY SKU_ID LIMIT 1"), {"r": RETAILER}).one()
    assert parse_quantity("double of last time", sku, RETAILER, engine=engine).quantity == 2 * last
    assert parse_quantity("same as last time", sku, RETAILER, engine=engine).quantity == last


@pytest.mark.parametrize("text_", ["2 box", "ek peti", "3 cartons", "5 case", "dedh peti"])
def test_box_peti_carton_need_clarification(text_):
    r = parse_quantity(text_)
    assert r.status == NEEDS_CLARIFICATION and r.code == "UNIT_CONVERSION_UNKNOWN" and r.quantity is None


@pytest.mark.parametrize("text_", ["a few more", "send a few more than last time", "thode aur", "kuch zyada"])
def test_ambiguous_quantity_needs_clarification(text_):
    r = parse_quantity(text_, last_quantity=12)
    assert r.status == NEEDS_CLARIFICATION and r.quantity is None


@pytest.mark.parametrize("text_,code", [("0", "ZERO"), ("zero", "ZERO"), ("-5", "NEGATIVE"),
                                        ("minus 3", "NEGATIVE"), ("2.5", "FRACTIONAL"), ("0.5 pieces", "FRACTIONAL")])
def test_invalid_quantities_rejected(text_, code, engine):
    r = parse_quantity(text_, "P001", engine=engine)
    assert r.status == REJECTED and r.code == code and r.quantity is None


def test_litre_quantities_are_not_silently_interpreted(engine):
    ok = parse_quantity("10 litre", "P006", engine=engine)            # 1-litre pack: README unit rule
    assert ok.status == OK and ok.quantity == 10
    for sku in ("P007", "P003", None):                               # 5-litre pack, 1-litre 'piece', unknown
        r = parse_quantity("10 litre", sku, engine=engine)
        assert r.status == NEEDS_CLARIFICATION and r.code == "LITRE_AMBIGUOUS"
    assert parse_quantity("2.5 litre", "P006", engine=engine).status == REJECTED
    assert parse_quantity("5", "P999", engine=engine).code == "UNKNOWN_SKU"


def test_pack_size_is_not_mistaken_for_quantity():
    assert parse_quantity("500 ml").status == NEEDS_CLARIFICATION
    assert parse_quantity("500 ml ke 15").status == NEEDS_CLARIFICATION


# ------------------------------------------------------------ inventory service
def test_available_stock_accounts_for_reservations(engine):
    base = get_available_stock("D001", SKU, engine)
    assert base == scalar(engine, "SELECT Available_Stock_Units FROM distributor_inventory WHERE Distributor_ID='D001' AND SKU_ID=:s", s=SKU)
    now = datetime(2026, 11, 20, 10, 0)
    with write_transaction(engine) as c:
        reserve_stock(c, "D001", RETAILER, [(SKU, 7)], "ORD-X", now)
    st = check_stock("D001", SKU, engine, now=now)
    assert st.reserved_units == 7 and st.available_units == base - 7 and st.snapshot_units == base
    assert release_reservations("ORD-X", engine) == 1
    assert get_available_stock("D001", SKU, engine) == base


def test_held_reservations_expire_and_released_do_not_count(engine):
    base = get_available_stock("D001", SKU, engine)
    with engine.begin() as c:
        c.execute(text("INSERT INTO inventory_reservations (distributor_id, sku_id, quantity_units, status, created_at, expires_at) "
                       "VALUES ('D001', :s, 5, 'HELD', '2026-11-20T10:00:00', '2026-11-20T10:30:00')"), {"s": SKU})
        c.execute(text("INSERT INTO inventory_reservations (distributor_id, sku_id, quantity_units, status, created_at) "
                       "VALUES ('D001', :s, 9, 'RELEASED', '2026-11-20T10:00:00')"), {"s": SKU})
    assert get_available_stock("D001", SKU, engine, now=datetime(2026, 11, 20, 10, 15)) == base - 5
    assert get_available_stock("D001", SKU, engine, now=datetime(2026, 11, 20, 10, 45)) == base


def test_stock_is_per_distributor_and_unknown_pair_is_zero(engine):
    set_stock(engine, "D001", SKU, 4)
    set_stock(engine, "D002", SKU, 400)
    assert get_available_stock("D001", SKU, engine) == 4
    assert get_available_stock("D002", SKU, engine) == 400
    assert get_available_stock("D999", SKU, engine) == 0 and not check_stock("D999", SKU, engine).exists
    now = datetime(2026, 11, 20, 10, 0)
    with write_transaction(engine) as c:
        reserve_stock(c, "D001", RETAILER, [(SKU, 4)], "ORD-Y", now)
    assert get_available_stock("D002", SKU, engine) == 400  # untouched


def test_failed_reservation_rolls_back_every_line(engine):
    from engine.inventory_service import InsufficientStockError
    set_stock(engine, "D001", "P001", 5)
    set_stock(engine, "D001", "P002", 1)
    with pytest.raises(InsufficientStockError):
        with write_transaction(engine) as c:
            reserve_stock(c, "D001", RETAILER, [("P001", 3), ("P002", 2)], "ORD-Z", datetime(2026, 11, 20))
    assert scalar(engine, "SELECT COUNT(*) FROM inventory_reservations") == 0
