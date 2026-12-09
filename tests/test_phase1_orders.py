"""Phase 1 tests: recommendations, carts, confirmation, operations, call planner, concurrency."""
from __future__ import annotations

import json
import threading
from datetime import datetime

import pytest
from sqlalchemy import text

from engine.inventory_service import get_available_stock
from engine.operations import (end_call, escalate_to_human, log_complaint, log_market_insight,
                               schedule_callback, set_do_not_call, start_call)
from engine.order_confirmation import confirm_order
from engine.order_manager import add_item, create_cart, get_summary, remove_item, update_item, cancel_cart
from engine.product_service import search_products
from engine.quantity_parser import parse_quantity
from engine.recommendation import recommend, round_half_up, suggested_quantity
from engine.db import get_engine
from tests.conftest import DNC_RETAILER, OTHER_RETAILER, RETAILER, SKU, scalar, set_stock

NOW = datetime(2026, 11, 20, 17, 30, 0)


def new_cart(engine, retailer=RETAILER) -> int:
    res = create_cart(retailer, engine=engine, now=NOW)
    assert res.ok, res
    return res.data["cart_id"]


def ready_cart(engine, items=((SKU, 5),), retailer=RETAILER) -> int:
    cid = new_cart(engine, retailer)
    for sku, q in items:
        assert add_item(cid, sku, q, engine, NOW).ok
    assert get_summary(cid, engine, now=NOW).ok  # read-back
    return cid


# ------------------------------------------------------------ carts
def test_normal_order_end_to_end(engine):
    """Search -> parse -> cart -> read-back -> explicit yes -> structured order + reservation."""
    call = start_call(RETAILER, engine=engine, now=NOW).data["call_id"]
    sku = search_products("Parachute 500 ml", engine).product.sku_id
    qty = parse_quantity("pandrah", sku, engine=engine).quantity
    cid = create_cart(RETAILER, call_id=call, engine=engine, now=NOW).data["cart_id"]
    assert add_item(cid, sku, qty, engine, NOW).code == "ITEM_ADDED"
    summary = get_summary(cid, engine, now=NOW).data
    assert summary["order_value_inr"] == 15 * 176.0 and summary["total_units"] == 15
    before = get_available_stock("D001", sku, engine, now=NOW)
    res = confirm_order(cid, True, "Haan, confirm kar dijiye", engine, NOW)
    assert res.ok and res.code == "ORDER_CONFIRMED"
    order = res.data["order"]
    assert order["retailer_id"] == RETAILER and order["distributor_id"] == "D001"
    assert order["order_value_inr"] == 2640.0 and order["status"] == "CONFIRMED"
    assert order["confirmation"] == {"explicit_consent": True, "confirmed_at": "2026-11-20T17:30:00",
                                     "utterance": "Haan, confirm kar dijiye"}
    assert order["lines"][0]["quantity_units"] == 15 and order["inventory_snapshot_date"] == "2026-11-20"
    assert order["pricing_basis"] == "Distributor_Billing_Price_INR" and order["call_id"] == call
    assert get_available_stock("D001", sku, engine, now=NOW) == before - 15
    stored = json.loads(scalar(engine, "SELECT order_json FROM orders WHERE order_id = :o", o=order["order_id"]))
    assert stored == order
    assert scalar(engine, "SELECT confirmed_at FROM orders") == "2026-11-20T17:30:00"


def test_billing_uses_distributor_price_not_mrp(engine):
    cid = ready_cart(engine, ((SKU, 10),))
    s = get_summary(cid, engine, now=NOW).data
    assert s["lines"][0]["unit_price_inr"] == 176.0 and s["order_value_inr"] == 1760.0  # MRP would be 2200
    order = confirm_order(cid, True, "yes", engine, NOW).data["order"]
    assert order["order_value_inr"] == 1760.0
    assert scalar(engine, "SELECT unit_price_inr FROM order_lines") == 176.0


def test_unknown_retailer_cannot_get_a_cart(engine):
    assert create_cart("R999", engine=engine).code == "UNKNOWN_RETAILER"


def test_dnc_retailer_cannot_get_a_cart(engine):
    assert create_cart(DNC_RETAILER, engine=engine).code == "DO_NOT_CALL"


def test_cart_updates_latest_quantity_wins(engine):
    cid = new_cart(engine)
    assert add_item(cid, SKU, 10, engine, NOW).code == "ITEM_ADDED"
    assert update_item(cid, SKU, 15, engine, NOW).code == "ITEM_REPLACED"
    assert add_item(cid, SKU, 12, engine, NOW).code == "ITEM_REPLACED"       # add on existing SKU replaces
    s = get_summary(cid, engine, now=NOW).data
    assert [(l["sku_id"], l["quantity_units"]) for l in s["lines"]] == [(SKU, 12)]
    assert remove_item(cid, SKU, engine, NOW).ok and get_summary(cid, engine, now=NOW).data["line_count"] == 0
    assert remove_item(cid, SKU, engine, NOW).code == "ITEM_NOT_IN_CART"
    assert update_item(cid, SKU, 3, engine, NOW).code == "ITEM_NOT_IN_CART"


@pytest.mark.parametrize("bad", [0, -1, -100, 2.5, "5", None, True])
def test_invalid_quantities_never_enter_cart(engine, bad):
    cid = new_cart(engine)
    assert add_item(cid, SKU, bad, engine, NOW).code == "INVALID_QUANTITY"
    assert get_summary(cid, engine, now=NOW).data["line_count"] == 0
    assert scalar(engine, "SELECT COUNT(*) FROM cart_items") == 0


def test_unknown_sku_and_cart(engine):
    cid = new_cart(engine)
    assert add_item(cid, "P999", 1, engine, NOW).code == "UNKNOWN_SKU"
    assert add_item(9999, SKU, 1, engine, NOW).code == "CART_NOT_FOUND"
    assert get_summary(9999, engine).code == "CART_NOT_FOUND"
    assert confirm_order(9999, True, "yes", engine).code == "CART_NOT_FOUND"


def test_out_of_stock_sku_rejected_and_demand_tracked(engine):
    set_stock(engine, "D001", SKU, 0)
    cid = new_cart(engine)
    res = add_item(cid, SKU, 10, engine, NOW)
    assert res.code == "OUT_OF_STOCK" and res.data["available_units"] == 0
    assert get_summary(cid, engine, now=NOW).data["line_count"] == 0
    row = scalar(engine, "SELECT shortfall_units FROM unmet_demand WHERE cart_id = :c", c=cid)
    assert row == 10


def test_insufficient_stock_not_accepted_and_shortfall_tracked(engine):
    set_stock(engine, "D001", SKU, 6)
    cid = new_cart(engine)
    res = add_item(cid, SKU, 10, engine, NOW)
    assert res.code == "INSUFFICIENT_STOCK" and res.data["available_units"] == 6 and res.data["unmet_units"] == 4
    assert get_summary(cid, engine, now=NOW).data["line_count"] == 0  # not silently clipped
    assert add_item(cid, SKU, 6, engine, NOW).ok                       # exactly available is fine
    with engine.connect() as c:
        r = c.execute(text("SELECT requested_units, available_units, shortfall_units, context FROM unmet_demand")).one()
    assert tuple(r) == (10, 6, 4, "INSUFFICIENT_STOCK")


def test_update_beyond_stock_keeps_previous_quantity(engine):
    set_stock(engine, "D001", SKU, 20)
    cid = new_cart(engine)
    add_item(cid, SKU, 10, engine, NOW)
    assert update_item(cid, SKU, 25, engine, NOW).code == "INSUFFICIENT_STOCK"
    assert get_summary(cid, engine, now=NOW).data["lines"][0]["quantity_units"] == 10


def test_cross_distributor_stock_is_never_used(engine):
    set_stock(engine, "D001", SKU, 0)      # retailer's distributor is empty
    set_stock(engine, "D002", SKU, 1000)   # another distributor has plenty
    cid = new_cart(engine, RETAILER)       # R002 -> D001
    assert add_item(cid, SKU, 1, engine, NOW).code == "OUT_OF_STOCK"
    rec = recommend(RETAILER, engine, NOW)
    assert all(i.sku_id != SKU for i in rec.items)
    # and the other retailer (D002) can order it
    other = new_cart(engine, OTHER_RETAILER)
    assert add_item(other, SKU, 5, engine, NOW).ok
    ready = get_summary(other, engine, now=NOW)
    assert confirm_order(other, True, "ok", engine, NOW).ok
    assert get_available_stock("D001", SKU, engine, now=NOW) == 0
    assert get_available_stock("D002", SKU, engine, now=NOW) == 995


def test_modification_resets_confirmation(engine):
    cid = ready_cart(engine, ((SKU, 5),))
    update_item(cid, SKU, 6, engine, NOW)                     # change after read-back
    res = confirm_order(cid, True, "yes", engine, NOW)
    assert res.code == "SUMMARY_NOT_READ_BACK" and scalar(engine, "SELECT COUNT(*) FROM orders") == 0
    get_summary(cid, engine, now=NOW)                          # read the corrected cart back
    assert confirm_order(cid, True, "yes", engine, NOW).ok
    assert scalar(engine, "SELECT quantity_units FROM order_lines") == 6   # only the corrected order


def test_cart_closed_after_confirmation_or_cancel(engine):
    cid = ready_cart(engine)
    assert confirm_order(cid, True, "yes", engine, NOW).ok
    assert add_item(cid, "P002", 1, engine, NOW).code == "CART_CLOSED"
    c2 = new_cart(engine)
    assert cancel_cart(c2, engine, NOW).ok and add_item(c2, SKU, 1, engine, NOW).code == "CART_CLOSED"
    assert confirm_order(c2, True, "yes", engine, NOW).code == "CART_CLOSED"


# ------------------------------------------------------------ confirmation
@pytest.mark.parametrize("consent", [False, None, "yes", "Yes", 1, "true"])
def test_explicit_consent_required(engine, consent):
    cid = ready_cart(engine)
    res = confirm_order(cid, consent, "haan", engine, NOW)
    assert not res.ok and res.code == "CONSENT_REQUIRED"
    assert scalar(engine, "SELECT COUNT(*) FROM orders") == 0
    assert scalar(engine, "SELECT COUNT(*) FROM inventory_reservations") == 0
    assert scalar(engine, "SELECT status FROM carts WHERE cart_id = :c", c=cid) == "OPEN"


def test_duplicate_confirmation_does_not_double_reserve(engine):
    cid = ready_cart(engine, ((SKU, 5),))
    first = confirm_order(cid, True, "yes", engine, NOW)
    avail = get_available_stock("D001", SKU, engine, now=NOW)
    second = confirm_order(cid, True, "yes again", engine, NOW)
    assert first.ok and not second.ok and second.code == "DUPLICATE_CONFIRMATION"
    assert second.data["order"] == first.data["order"]
    assert scalar(engine, "SELECT COUNT(*) FROM orders") == 1
    assert scalar(engine, "SELECT COUNT(*) FROM inventory_reservations") == 1
    assert get_available_stock("D001", SKU, engine, now=NOW) == avail


def test_stock_revalidated_at_confirmation(engine):
    set_stock(engine, "D001", SKU, 20)
    cid = ready_cart(engine, ((SKU, 15),))
    set_stock(engine, "D001", SKU, 10)        # stock dropped after the read-back
    res = confirm_order(cid, True, "yes", engine, NOW)
    assert res.code == "STOCK_CHANGED" and res.data["shortages"][0]["available_units"] == 10
    assert scalar(engine, "SELECT COUNT(*) FROM orders") == 0 and scalar(engine, "SELECT COUNT(*) FROM inventory_reservations") == 0
    assert scalar(engine, "SELECT context FROM unmet_demand") == "STOCK_CHANGED_AT_CONFIRMATION"
    assert confirm_order(cid, True, "yes", engine, NOW).code == "SUMMARY_NOT_READ_BACK"  # must re-read


def test_stock_reservation_blocks_second_cart(engine):
    set_stock(engine, "D001", SKU, 10)
    a, b = ready_cart(engine, ((SKU, 8),)), ready_cart(engine, ((SKU, 8),), retailer="R003")
    assert confirm_order(a, True, "yes", engine, NOW).ok
    assert get_available_stock("D001", SKU, engine, now=NOW) == 2
    assert confirm_order(b, True, "yes", engine, NOW).code == "STOCK_CHANGED"
    assert get_available_stock("D001", SKU, engine, now=NOW) == 2


def test_multi_line_confirmation_is_all_or_nothing(engine):
    set_stock(engine, "D001", "P001", 10)
    set_stock(engine, "D001", "P002", 10)
    cid = ready_cart(engine, (("P001", 5), ("P002", 8)))
    set_stock(engine, "D001", "P002", 3)
    assert confirm_order(cid, True, "yes", engine, NOW).code == "STOCK_CHANGED"
    assert get_available_stock("D001", "P001", engine, now=NOW) == 10   # first line NOT reserved
    assert scalar(engine, "SELECT COUNT(*) FROM inventory_reservations") == 0


def test_empty_cart_cannot_be_confirmed(engine):
    cid = new_cart(engine)
    get_summary(cid, engine, now=NOW)
    assert confirm_order(cid, True, "yes", engine, NOW).code == "EMPTY_CART"


def test_dnc_requested_mid_call_blocks_confirmation(engine):
    cid = ready_cart(engine)
    assert set_do_not_call(RETAILER, "do not call again", engine=engine, now=NOW).ok
    assert confirm_order(cid, True, "yes", engine, NOW).code == "DO_NOT_CALL"
    assert scalar(engine, "SELECT COUNT(*) FROM orders") == 0


def test_order_flags_and_missing_utterance(engine):
    set_stock(engine, "D001", SKU, 12)
    cid = ready_cart(engine, ((SKU, 5),))
    add_item(cid, SKU, 50, engine, NOW)            # fails -> unmet demand recorded
    get_summary(cid, engine, now=NOW)
    order = confirm_order(cid, True, None, engine, NOW).data["order"]
    assert "UNMET_DEMAND_RECORDED" in order["flags"] and "CONFIRMATION_UTTERANCE_MISSING" in order["flags"]
    assert order["unmet_demand"][0]["shortfall_units"] == 38 and order["confirmation"]["utterance"] is None


# ------------------------------------------------------------ concurrency
def test_concurrent_reservations_never_oversell(tmp_path, template_db):
    import shutil
    dst = tmp_path / "conc.db"
    shutil.copy(template_db, dst)
    eng = get_engine(f"sqlite:///{dst}")
    set_stock(eng, "D001", SKU, 10)
    retailers = ["R002", "R003", "R004", "R005", "R006", "R007", "R008", "R009"]  # all D001
    carts = [ready_cart(eng, ((SKU, 3),), retailer=r) for r in retailers]
    barrier, results = threading.Barrier(len(carts)), []

    def worker(cid: int) -> None:
        barrier.wait()
        results.append(confirm_order(cid, True, "yes", eng, NOW))

    threads = [threading.Thread(target=worker, args=(c,)) for c in carts]
    [t.start() for t in threads]
    [t.join() for t in threads]
    ok = [r for r in results if r.ok]
    assert len(results) == 8 and len(ok) == 3                       # floor(10 / 3)
    assert {r.code for r in results if not r.ok} == {"STOCK_CHANGED"}
    assert scalar(eng, "SELECT SUM(quantity_units) FROM inventory_reservations") == 9
    assert get_available_stock("D001", SKU, eng, now=NOW) == 1
    eng.dispose()


def test_concurrent_double_confirmation_of_same_cart(tmp_path, template_db):
    import shutil
    dst = tmp_path / "dup.db"
    shutil.copy(template_db, dst)
    eng = get_engine(f"sqlite:///{dst}")
    cid = ready_cart(eng, ((SKU, 4),))
    barrier, results = threading.Barrier(6), []

    def worker() -> None:
        barrier.wait()
        results.append(confirm_order(cid, True, "yes", eng, NOW))

    ts = [threading.Thread(target=worker) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sum(r.ok for r in results) == 1
    assert sum(r.code == "DUPLICATE_CONFIRMATION" for r in results) == 5
    assert scalar(eng, "SELECT COUNT(*) FROM orders") == 1
    assert scalar(eng, "SELECT SUM(quantity_units) FROM inventory_reservations") == 4
    eng.dispose()


# ------------------------------------------------------------ recommendation
def _history(engine, retailer):
    with engine.connect() as c:
        return {r[0]: r for r in c.execute(text(
            "SELECT SKU_ID, Last_Order_Quantity_Units, Previous_Order_Quantity_Units, Average_Monthly_Quantity_Units, "
            "Days_Since_Last_Order FROM purchase_history WHERE Retailer_ID = :r"), {"r": retailer})}


def test_replenishment_first_ordered_by_overdue_and_quantity_formula(engine):
    rec = recommend(RETAILER, engine, NOW)
    freq = scalar(engine, "SELECT Purchase_Frequency_Days FROM retailer_preferences WHERE Retailer_ID = :r", r=RETAILER)
    hist = _history(engine, RETAILER)
    repl = [i for i in rec.items if i.kind == "REPLENISHMENT"]
    assert repl and rec.items[: len(repl)] == repl                       # replenishment before cross-sell
    ratios = [hist[i.sku_id][4] / freq for i in repl]
    assert ratios == sorted(ratios, reverse=True) and all(r >= 1 for r in ratios)
    for i in repl:
        _, last, prev, avg, _d = hist[i.sku_id]
        avail = get_available_stock("D001", i.sku_id, engine, now=NOW)
        expected = min(round_half_up(avg * freq / 30), round_half_up(1.2 * max(last, prev)), avail)
        assert i.suggested_quantity == expected and "Due for replenishment" in i.reasoning
        assert i.basis["days_since_last_order"] >= freq
    due_ids = {s for s, h in hist.items() if h[4] >= freq}
    skipped_not_due = {s["sku_id"] for s in rec.skipped if s["reason"] == "NOT_DUE"}
    assert skipped_not_due == set(hist) - due_ids


def test_out_of_stock_never_recommended(engine):
    first = recommend(RETAILER, engine, NOW).items[0].sku_id
    set_stock(engine, "D001", first, 0)
    rec = recommend(RETAILER, engine, NOW)
    assert first not in {i.sku_id for i in rec.items}
    assert {"sku_id": first, "kind": "REPLENISHMENT", "reason": "OUT_OF_STOCK", "available_units": 0} in rec.skipped


def test_quantity_capped_by_available_stock_net_of_reservations(engine):
    item = recommend(RETAILER, engine, NOW).items[0]
    assert (item.suggested_quantity or 0) >= 2
    set_stock(engine, "D001", item.sku_id, 2)
    assert recommend(RETAILER, engine, NOW).items[0].suggested_quantity == 2
    with engine.begin() as c:                        # an active reservation leaves only 1
        c.execute(text("INSERT INTO inventory_reservations (distributor_id, sku_id, quantity_units, status, created_at) "
                       "VALUES ('D001', :s, 1, 'CONFIRMED', '2026-11-20T10:00:00')"), {"s": item.sku_id})
    assert recommend(RETAILER, engine, NOW).items[0].suggested_quantity == 1


def test_suggested_quantity_formula_and_rounding():
    assert round_half_up(2.5) == 3 and round_half_up(0.5) == 1 and round_half_up(1.4) == 1
    qty, terms = suggested_quantity(avg_monthly=10, freq_days=15, last_qty=6, prev_qty=4, available=100)
    assert terms == {"cycle_need": 5, "history_cap": 7, "available_stock": 100} and qty == 5
    assert suggested_quantity(30, 30, 5, 5, 100)[0] == 6       # history cap binds: round(1.2*5)
    assert suggested_quantity(30, 30, 50, 50, 4)[0] == 4       # stock binds
    assert suggested_quantity(1, 12, 1, 1, 50)[0] == 0         # round(0.4)=0 -> nothing to recommend


def test_at_most_one_cross_sell_and_only_when_supported(engine):
    rid = scalar(engine, "SELECT Retailer_ID FROM retailer_preferences WHERE Cross_Sell_Opportunity = 'Saffola Oats cross-sell' "
                         "AND Do_Not_Call_Flag = 'No' ORDER BY Retailer_ID LIMIT 1")
    dist = scalar(engine, "SELECT Distributor_ID FROM retailer_master WHERE Retailer_ID = :r", r=rid)
    rec = recommend(rid, engine, NOW)
    assert sum(i.kind == "CROSS_SELL" for i in rec.items) <= 1
    cross = [i for i in rec.items if i.kind == "CROSS_SELL"]
    if cross:
        assert cross[0].product_name == "Saffola Oats" and cross[0].available_units > 0
    # remove all Saffola Oats history -> the flag is no longer supported and must be rejected
    with engine.begin() as c:
        c.execute(text("DELETE FROM purchase_history WHERE Retailer_ID = :r AND SKU_ID IN ('P009', 'P010')"), {"r": rid})
    rec2 = recommend(rid, engine, NOW)
    assert not [i for i in rec2.items if i.kind == "CROSS_SELL"] and "rejected" in rec2.cross_sell_note


def test_cross_sell_not_offered_when_target_out_of_stock(engine):
    rid = scalar(engine, "SELECT Retailer_ID FROM retailer_preferences WHERE Cross_Sell_Opportunity = 'Saffola Oats cross-sell' "
                         "AND Do_Not_Call_Flag = 'No' ORDER BY Retailer_ID LIMIT 1")
    dist = scalar(engine, "SELECT Distributor_ID FROM retailer_master WHERE Retailer_ID = :r", r=rid)
    for sku in ("P009", "P010"):
        set_stock(engine, dist, sku, 0)
    rec = recommend(rid, engine, NOW)
    assert not [i for i in rec.items if i.kind == "CROSS_SELL"]


def test_no_cross_sell_when_no_opportunity_and_dnc_gets_nothing(engine):
    rid = scalar(engine, "SELECT Retailer_ID FROM retailer_preferences WHERE Cross_Sell_Opportunity = 'No clear opportunity' "
                         "AND Do_Not_Call_Flag = 'No' ORDER BY Retailer_ID LIMIT 1")
    assert not [i for i in recommend(rid, engine, NOW).items if i.kind == "CROSS_SELL"]
    dnc = recommend(DNC_RETAILER, engine, NOW)
    assert dnc.status == "DO_NOT_CALL" and dnc.items == []
    assert recommend("R999", engine, NOW).status == "UNKNOWN_RETAILER"


def test_recommendation_is_deterministic(engine):
    assert recommend(RETAILER, engine, NOW).as_dict() == recommend(RETAILER, engine, NOW).as_dict()


# ------------------------------------------------------------ operations
def test_call_lifecycle_and_structured_records(engine):
    call = start_call(RETAILER, engine=engine, now=NOW).data["call_id"]
    cb = schedule_callback(RETAILER, datetime(2026, 11, 20, 17, 0), "busy, call after 5 PM", call, engine, NOW)
    assert cb.ok and cb.data["status"] == "PENDING" and cb.data["requested_for"] == "2026-11-20T17:00:00"
    ins = log_market_insight(RETAILER, "Competitor running a 10% scheme", "COMPETITOR_ACTIVITY", call, engine, NOW)
    assert ins.ok and scalar(engine, "SELECT COUNT(*) FROM orders") == 0
    end = end_call(call, "CALLBACK_SCHEDULED", "retailer busy", engine, NOW)
    assert end.ok and scalar(engine, "SELECT outcome FROM calls WHERE call_id = :c", c=call) == "CALLBACK_SCHEDULED"
    assert end_call(call, "NO_ORDER", engine=engine).code == "CALL_ALREADY_ENDED"
    assert end_call(999, "NO_ORDER", engine=engine).code == "UNKNOWN_CALL"
    assert end_call(call, "BOGUS", engine=engine).code == "INVALID_OUTCOME"


def test_complaint_creates_linked_escalation(engine):
    res = log_complaint(RETAILER, "Last order arrived with wrong quantity", "WRONG_QUANTITY", engine=engine, now=NOW)
    assert res.ok and res.data["escalation_id"]
    row = scalar(engine, "SELECT complaint_id FROM escalations WHERE escalation_id = :e", e=res.data["escalation_id"])
    assert row == res.data["complaint_id"]
    assert log_complaint(RETAILER, "   ", engine=engine).code == "DESCRIPTION_REQUIRED"
    assert log_complaint(RETAILER, "x", "NOT_A_CATEGORY", engine=engine).code == "INVALID_CATEGORY"


def test_escalate_and_validation(engine):
    assert escalate_to_human(RETAILER, "wants a sales representative", engine=engine, now=NOW).ok
    assert escalate_to_human(RETAILER, " ", engine=engine).code == "REASON_REQUIRED"
    assert escalate_to_human("R999", "x", engine=engine).code == "UNKNOWN_RETAILER"
    assert escalate_to_human(RETAILER, "x", call_id=12345, engine=engine).code == "UNKNOWN_CALL"


def test_do_not_call_cancels_pending_callbacks_and_blocks_new(engine):
    schedule_callback(RETAILER, datetime(2026, 11, 21, 12, 0), engine=engine, now=NOW)
    res = set_do_not_call(RETAILER, "do not call again", engine=engine, now=NOW)
    assert res.ok and res.data["callbacks_cancelled"] == 1
    assert set_do_not_call(RETAILER, engine=engine, now=NOW).ok            # idempotent
    assert scalar(engine, "SELECT COUNT(*) FROM dnc_registry") == 1
    assert schedule_callback(RETAILER, datetime(2026, 11, 22, 12, 0), engine=engine).code == "DO_NOT_CALL"
    assert start_call(RETAILER, engine=engine).code == "DO_NOT_CALL"
