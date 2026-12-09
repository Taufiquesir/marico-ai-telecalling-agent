"""Call planner tests: Priority = 0.40*Due + 0.25*Value + 0.20*StockRisk + 0.15*CrossSell (plan, page 8)."""
from __future__ import annotations

from datetime import datetime, timedelta
from fractions import Fraction

import pytest
from sqlalchemy import text

from config.business_rules import PRIORITY_WEIGHTS
from engine.call_planner import compute_priority, due_share, rank_call_list
from engine.operations import (log_complaint, record_busy, record_no_answer, resolve_escalation,
                               escalate_to_human, schedule_callback, set_do_not_call, start_call)
from engine.order_manager import add_item, create_cart
from engine.order_confirmation import confirm_order
from tests.conftest import DNC_RETAILER, OTHER_RETAILER, RETAILER, scalar

DAY, SLOT = "2026-11-20", "17:30"
NOW = datetime(2026, 11, 20, 17, 30)
FREQ = 25  # 0.8 * 25 = 20.0 exactly, so days=20 sits ON the due boundary


def plan(engine, day=DAY, slot=SLOT):
    return rank_call_list(day, slot, engine)


def assess(engine, rid, **kw):
    return next(a for a in plan(engine, **kw).assessments if a.retailer_id == rid)


def reasons_of(engine, rid, **kw):
    return assess(engine, rid, **kw).exclusion_reasons


def ranked_ids(p):
    return [a.retailer_id for a in p.ranked]


def scenario(engine, rid, *, due, value, stock_risk, cross_sell):
    """Put one retailer into an exact (Due, Value, StockRisk, CrossSell) state; each dimension is 0 or 1."""
    dist = scalar(engine, "SELECT Distributor_ID FROM retailer_master WHERE Retailer_ID = :r", r=rid)
    days = 20 if due else 0                       # 20 = 0.8 * 25 -> due (>=); 0 -> not due
    with engine.begin() as c:
        c.execute(text("UPDATE retailer_preferences SET Purchase_Frequency_Days = :f, Typical_Order_Value_INR = :v, "
                       "Cross_Sell_Opportunity = :x WHERE Retailer_ID = :r"),
                  {"f": FREQ, "v": 10_000_000 if value else 0, "r": rid,
                   "x": "Saffola Oats cross-sell" if cross_sell else "No clear opportunity"})
        c.execute(text("DELETE FROM purchase_history WHERE Retailer_ID = :r"), {"r": rid})
        for n, sku in enumerate(("P001", "P002", "P009")):
            c.execute(text("INSERT INTO purchase_history VALUES (:t, :r, :s, '2026-11-01', 5, 5, 10, :d)"),
                      {"t": f"TSC-{rid}-{n}", "r": rid, "s": sku, "d": days})
        for sku in ("P001", "P002", "P009", "P010"):
            c.execute(text("UPDATE distributor_inventory SET Available_Stock_Units = 100, Stock_Status = 'Available' "
                           "WHERE Distributor_ID = :d AND SKU_ID = :s"), {"d": dist, "s": sku})
        if stock_risk:
            c.execute(text("UPDATE distributor_inventory SET Stock_Status = 'Low stock' "
                           "WHERE Distributor_ID = :d AND SKU_ID = 'P001'"), {"d": dist})


def score_of(engine, rid, **dims):
    scenario(engine, rid, **dims)
    return assess(engine, rid)


Z = dict(due=0, value=0, stock_risk=0, cross_sell=0)


# ------------------------------------------------------------ the formula
def test_weights_are_exactly_the_plan_and_have_no_callback_term():
    assert PRIORITY_WEIGHTS == {"due": 0.40, "value": 0.25, "stock_risk": 0.20, "cross_sell": 0.15}
    assert "callback_due" not in PRIORITY_WEIGHTS
    assert sum(Fraction(str(w)) for w in PRIORITY_WEIGHTS.values()) == 1


def test_pure_formula_extremes():
    assert compute_priority(1, 1, 1, 1)[0] == 1.0
    assert compute_priority(0, 0, 0, 0)[0] == 0.0
    assert compute_priority(None, None, None, None)[0] == 0.0     # missing never scores


def test_all_four_dimensions_equal_one_scores_exactly_one(engine):
    a = score_of(engine, RETAILER, due=1, value=1, stock_risk=1, cross_sell=1)
    assert a.components == {"due": 1.0, "value": 1.0, "stock_risk": 1.0, "cross_sell": 1.0}
    assert a.score == 1.0 and a.missing_inputs == []


def test_all_dimensions_zero_scores_exactly_zero(engine):
    a = score_of(engine, RETAILER, **Z)
    assert a.components == {"due": 0.0, "value": 0.0, "stock_risk": 0.0, "cross_sell": 0.0}
    assert a.score == 0.0


def test_increasing_only_stock_risk_adds_020(engine):
    base = score_of(engine, RETAILER, **Z).score
    up = score_of(engine, RETAILER, **{**Z, "stock_risk": 1})
    assert up.score - base == pytest.approx(0.20, abs=1e-9)
    assert up.components == {"due": 0.0, "value": 0.0, "stock_risk": 1.0, "cross_sell": 0.0}


def test_increasing_only_cross_sell_adds_015(engine):
    base = score_of(engine, RETAILER, **Z).score
    up = score_of(engine, RETAILER, **{**Z, "cross_sell": 1})
    assert up.score - base == pytest.approx(0.15, abs=1e-9)
    assert up.components["cross_sell"] == 1.0 and up.components["stock_risk"] == 0.0


@pytest.mark.parametrize("dim,weight", [("due", 0.40), ("value", 0.25)])
def test_increasing_only_due_or_value_adds_its_weight(engine, dim, weight):
    base = score_of(engine, RETAILER, **Z).score
    assert score_of(engine, RETAILER, **{**Z, dim: 1}).score - base == pytest.approx(weight, abs=1e-9)


def test_score_equals_sum_of_contributions(engine):
    for a in plan(engine).assessments:
        if a.score is not None:
            assert a.score == pytest.approx(sum(a.contributions.values()), abs=1e-8)


# ------------------------------------------------------------ Due
def test_due_threshold_boundary_is_inclusive_at_80_percent():
    assert due_share([20], 25) == 1            # 20 == 0.8 * 25 -> due
    assert due_share([19], 25) == 0            # just below
    assert due_share([20, 19, 19, 25], 25) == Fraction(2, 4)
    assert due_share([22], 27) == 1 and due_share([21], 27) == 0   # 0.8 * 27 = 21.6


def test_due_missing_inputs_are_none_not_zero():
    assert due_share([], 25) is None and due_share([None, None], 25) is None
    assert due_share([20], None) is None and due_share([20], 0) is None
    assert due_share([None, 20], 25) == 1      # unknown days ignored, not counted as not-due


def test_missing_inputs_do_not_invent_score(engine):
    with engine.begin() as c:
        c.execute(text("DELETE FROM purchase_history WHERE Retailer_ID = :r"), {"r": RETAILER})
        c.execute(text("UPDATE retailer_preferences SET Cross_Sell_Opportunity = NULL, Typical_Order_Value_INR = NULL "
                       "WHERE Retailer_ID = :r"), {"r": RETAILER})
    a = assess(engine, RETAILER)
    assert a.components == {"due": None, "value": None, "stock_risk": None, "cross_sell": None}
    assert set(a.missing_inputs) == {"due", "value", "stock_risk", "cross_sell"} and a.score == 0.0


# ------------------------------------------------------------ Value normalisation
def test_value_is_min_max_over_whole_population(engine):
    with engine.connect() as c:
        vals = {r[0]: r[1] for r in c.execute(text("SELECT Retailer_ID, Typical_Order_Value_INR FROM retailer_preferences"))}
    lo, hi = min(vals.values()), max(vals.values())
    p = plan(engine)
    got = {a.retailer_id: a.components["value"] for a in p.assessments if a.components}
    for rid, v in vals.items():
        if rid in got:
            assert got[rid] == pytest.approx((v - lo) / (hi - lo), abs=1e-9)
    assert max(got.values()) == 1.0 or max(vals, key=vals.get) == DNC_RETAILER
    assert all(0.0 <= v <= 1.0 for v in got.values())


def test_value_does_not_depend_on_the_time_slot(engine):
    a, b = assess(engine, RETAILER, slot="10:00"), assess(engine, RETAILER, slot="17:30")
    assert a.components == b.components and a.score == b.score


def test_value_is_missing_when_every_retailer_has_the_same_value(engine):
    with engine.begin() as c:
        c.execute(text("UPDATE retailer_preferences SET Typical_Order_Value_INR = 5000"))
    a = assess(engine, RETAILER)
    assert a.components["value"] is None and "value" in a.missing_inputs


# ------------------------------------------------------------ DNC
def test_dnc_retailers_never_eligible(engine):
    p = plan(engine)
    a = next(x for x in p.assessments if x.retailer_id == DNC_RETAILER)
    assert not a.eligible and a.exclusion_reasons == ["DO_NOT_CALL"] and a.score is None and a.components == {}
    assert DNC_RETAILER not in ranked_ids(p)
    # even with a due retailer-requested callback inserted directly
    with engine.begin() as c:
        c.execute(text("INSERT INTO callbacks (retailer_id, requested_for, status, created_at, kind) VALUES "
                       "(:r, '2026-11-20T17:00:00', 'PENDING', '2026-11-20T10:00:00', 'RETAILER_REQUESTED')"), {"r": DNC_RETAILER})
    assert DNC_RETAILER not in ranked_ids(plan(engine))
    set_do_not_call(RETAILER, "stop calling", engine=engine, now=NOW)
    assert reasons_of(engine, RETAILER) == ["DO_NOT_CALL"] and RETAILER not in ranked_ids(plan(engine))


# ------------------------------------------------------------ preferred window
def test_window_boundaries(engine):
    assert RETAILER in ranked_ids(plan(engine, slot="17:00"))               # start inclusive
    assert RETAILER in ranked_ids(plan(engine, slot="18:59"))
    assert reasons_of(engine, RETAILER, slot="19:00") == ["OUTSIDE_PREFERRED_WINDOW"]   # end exclusive
    assert reasons_of(engine, RETAILER, slot="16:59") == ["OUTSIDE_PREFERRED_WINDOW"]


def test_missing_window_is_excluded_not_guessed(engine):
    with engine.begin() as c:
        c.execute(text("UPDATE retailer_preferences SET Preferred_Calling_Window = NULL WHERE Retailer_ID = :r"), {"r": RETAILER})
    assert reasons_of(engine, RETAILER) == ["MISSING_PREFERRED_WINDOW"]


# ------------------------------------------------------------ 3-day cooldown
def _call_at(engine, when):
    return start_call(RETAILER, engine=engine, now=when)


def test_recent_call_triggers_three_day_cooldown(engine):
    _call_at(engine, NOW - timedelta(hours=2))
    assert reasons_of(engine, RETAILER) == ["RECENTLY_CALLED"]
    assert RETAILER not in ranked_ids(plan(engine))


def test_cooldown_boundary_is_exactly_three_days(engine):
    _call_at(engine, NOW - timedelta(days=3) + timedelta(minutes=1))     # 2d 23h 59m ago -> still cooling down
    assert reasons_of(engine, RETAILER) == ["RECENTLY_CALLED"]
    engine.dispose()


def test_cooldown_ends_at_three_days(engine):
    _call_at(engine, NOW - timedelta(days=3))                            # exactly 72h ago -> eligible again
    assert RETAILER in ranked_ids(plan(engine))
    assert RETAILER in ranked_ids(plan(engine, day="2026-11-24"))


def test_cooldown_exempt_for_requested_callback(engine):
    _call_at(engine, NOW - timedelta(hours=5))
    assert "RECENTLY_CALLED" in reasons_of(engine, RETAILER)
    schedule_callback(RETAILER, datetime(2026, 11, 20, 17, 0), "call me", engine=engine, now=NOW - timedelta(hours=4))
    a = assess(engine, RETAILER)
    assert a.eligible and a.callback_due and a.exclusion_reasons == []


# ------------------------------------------------------------ complaints
def test_unresolved_complaint_escalation_excludes_retailer(engine):
    res = log_complaint(RETAILER, "wrong quantity delivered", "WRONG_QUANTITY", engine=engine, now=NOW)
    assert reasons_of(engine, RETAILER) == ["OPEN_COMPLAINT_ESCALATION"]
    assert RETAILER not in ranked_ids(plan(engine))
    assert resolve_escalation(res.data["escalation_id"], engine).ok          # human resolved it
    assert RETAILER in ranked_ids(plan(engine))


def test_complaint_without_escalation_or_human_request_does_not_exclude(engine):
    log_complaint(RETAILER, "late delivery", "LATE_DELIVERY", escalate=False, engine=engine, now=NOW)
    escalate_to_human(OTHER_RETAILER, "wants a sales rep", source="HUMAN_REQUEST", engine=engine, now=NOW)
    assert "OPEN_COMPLAINT_ESCALATION" not in reasons_of(engine, RETAILER)
    assert "OPEN_COMPLAINT_ESCALATION" not in reasons_of(engine, OTHER_RETAILER)


# ------------------------------------------------------------ callbacks
def _wide_windows(engine, *rids):
    with engine.begin() as c:
        for r in rids:
            c.execute(text("UPDATE retailer_preferences SET Preferred_Calling_Window = '00:00-23:59' WHERE Retailer_ID = :r"), {"r": r})


def test_callback_has_priority_independent_of_score(engine):
    _wide_windows(engine, RETAILER, OTHER_RETAILER)
    low = score_of(engine, RETAILER, **Z)                                       # score 0.0
    high = score_of(engine, OTHER_RETAILER, due=1, value=1, stock_risk=1, cross_sell=1)  # score 1.0
    schedule_callback(RETAILER, datetime(2026, 11, 20, 17, 0), "after 5 PM", engine=engine, now=NOW - timedelta(hours=3))
    p = plan(engine)
    assert low.score == 0.0 and high.score == 1.0
    assert ranked_ids(p)[0] == RETAILER and p.ranked[0].tier == "CALLBACK"
    assert p.ranked[1].retailer_id == OTHER_RETAILER and p.ranked[1].tier == "SCORE"   # highest-scoring non-callback


def test_callbacks_ordered_by_requested_time_then_id(engine):
    _wide_windows(engine, RETAILER, OTHER_RETAILER)
    schedule_callback(OTHER_RETAILER, datetime(2026, 11, 20, 16, 0), engine=engine, now=NOW - timedelta(hours=5))
    schedule_callback(RETAILER, datetime(2026, 11, 20, 17, 0), engine=engine, now=NOW - timedelta(hours=5))
    assert ranked_ids(plan(engine))[:2] == [OTHER_RETAILER, RETAILER]


def test_callback_not_called_before_requested_time_but_called_at_it(engine):
    schedule_callback(RETAILER, datetime(2026, 11, 20, 18, 0), "after 6", engine=engine, now=NOW)
    assert reasons_of(engine, RETAILER, slot="17:59") == ["CALLBACK_SCHEDULED_LATER"]
    a = assess(engine, RETAILER, slot="18:00")                                   # exactly at the requested time
    assert a.eligible and a.callback_due and plan(engine, slot="18:00").ranked[0].retailer_id == RETAILER


def test_due_callback_overrides_preferred_window(engine):
    with engine.begin() as c:
        c.execute(text("UPDATE retailer_preferences SET Preferred_Calling_Window = '10:00-12:00' WHERE Retailer_ID = :r"), {"r": RETAILER})
    assert reasons_of(engine, RETAILER) == ["OUTSIDE_PREFERRED_WINDOW"]
    schedule_callback(RETAILER, datetime(2026, 11, 20, 17, 0), engine=engine, now=NOW - timedelta(hours=2))
    assert assess(engine, RETAILER).eligible


def test_placing_the_callback_fulfils_it(engine):
    schedule_callback(RETAILER, datetime(2026, 11, 20, 17, 0), engine=engine, now=NOW - timedelta(hours=2))
    start_call(RETAILER, engine=engine, now=NOW)
    assert scalar(engine, "SELECT status FROM callbacks WHERE retailer_id = :r", r=RETAILER) == "DONE"
    assert not assess(engine, RETAILER, slot="17:45").callback_due


# ------------------------------------------------------------ no answer / busy
def _wide(engine):
    with engine.begin() as c:
        c.execute(text("UPDATE retailer_preferences SET Preferred_Calling_Window = '10:00-20:00' WHERE Retailer_ID = :r"), {"r": RETAILER})


def test_no_answer_retries_twice_two_hours_apart_then_stops(engine):
    _wide(engine)
    t0 = datetime(2026, 11, 20, 11, 0)
    c1 = start_call(RETAILER, engine=engine, now=t0).data["call_id"]
    r1 = record_no_answer(c1, engine, t0)
    assert r1.code == "RETRY_SCHEDULED" and r1.data["retry_number"] == 1 and r1.data["retry_at"] == "2026-11-20T13:00:00"
    assert set(reasons_of(engine, RETAILER, slot="12:59")) == {"RETRY_NOT_DUE", "RECENTLY_CALLED"}
    due = assess(engine, RETAILER, slot="13:00")
    assert due.eligible and due.retry_due and not due.callback_due        # cooldown-exempt, but no callback priority
    t1 = datetime(2026, 11, 20, 13, 0)
    c2 = start_call(RETAILER, engine=engine, now=t1).data["call_id"]
    r2 = record_no_answer(c2, engine, t1)
    assert r2.code == "RETRY_SCHEDULED" and r2.data["retry_number"] == 2 and r2.data["retry_at"] == "2026-11-20T15:00:00"
    t2 = datetime(2026, 11, 20, 15, 0)
    c3 = start_call(RETAILER, engine=engine, now=t2).data["call_id"]
    assert record_no_answer(c3, engine, t2).code == "RETRIES_EXHAUSTED"
    assert scalar(engine, "SELECT COUNT(*) FROM callbacks WHERE kind = 'NO_ANSWER_RETRY'") == 2
    assert reasons_of(engine, RETAILER, slot="15:30") == ["RECENTLY_CALLED"]    # normal cooldown applies again


def test_no_answer_retry_must_fall_inside_preferred_window(engine):     # window 17:00-19:00
    c = start_call(RETAILER, engine=engine, now=datetime(2026, 11, 20, 17, 30)).data["call_id"]
    r = record_no_answer(c, engine, datetime(2026, 11, 20, 17, 30))      # retry 19:30 -> outside
    assert r.code == "NO_RETRY_WINDOW" and scalar(engine, "SELECT COUNT(*) FROM callbacks") == 0
    c = start_call(OTHER_RETAILER, engine=engine, now=datetime(2026, 11, 20, 16, 59)).data["call_id"]
    r = record_no_answer(c, engine, datetime(2026, 11, 20, 16, 59))      # R011 window 17:00-19:00 -> 18:59 inside
    assert r.code == "RETRY_SCHEDULED"
    c = start_call("R003", engine=engine, now=datetime(2026, 11, 20, 17, 0)).data["call_id"]
    w = scalar(engine, "SELECT Preferred_Calling_Window FROM retailer_preferences WHERE Retailer_ID = 'R003'")
    assert w and record_no_answer(c, engine, datetime(2026, 11, 20, 17, 0)).code in {"RETRY_SCHEDULED", "NO_RETRY_WINDOW"}


def test_busy_schedules_callback_and_never_pushes_an_order(engine):
    call = start_call(RETAILER, engine=engine, now=NOW).data["call_id"]
    cart = create_cart(RETAILER, call_id=call, engine=engine, now=NOW).data["cart_id"]
    assert add_item(cart, "P001", 3, engine, NOW).ok
    res = record_busy(call, datetime(2026, 11, 20, 18, 30), "busy, call after 6:30", engine, NOW)
    assert res.ok and res.data["order_pushed"] is False and res.data["open_carts_cancelled"] == 1
    assert scalar(engine, "SELECT kind FROM callbacks WHERE call_id = :c", c=call) == "RETAILER_REQUESTED"
    assert scalar(engine, "SELECT outcome FROM calls WHERE call_id = :c", c=call) == "CALLBACK_SCHEDULED"
    assert confirm_order(cart, True, "yes", engine, NOW).code == "CART_CLOSED"
    assert scalar(engine, "SELECT COUNT(*) FROM orders") == 0
    assert record_busy(call, datetime(2026, 11, 20, 19, 0), engine=engine).code == "CALL_ALREADY_ENDED"


def test_busy_requires_a_callback_time(engine):
    call = start_call(RETAILER, engine=engine, now=NOW).data["call_id"]
    assert record_busy(call, None, engine=engine).code == "CALLBACK_TIME_REQUIRED"
    assert scalar(engine, "SELECT COUNT(*) FROM callbacks") == 0 and scalar(engine, "SELECT ended_at FROM calls") is None


# ------------------------------------------------------------ reporting / determinism
def test_every_retailer_gets_a_breakdown_and_reasons(engine):
    log_complaint(RETAILER, "wrong quantity", "WRONG_QUANTITY", engine=engine, now=NOW)
    _call_at(engine, datetime(2026, 11, 20, 9, 0))     # before the 10:30 slot, so it counts as recent
    p = plan(engine, slot="10:30")
    assert len(p.assessments) == 100 and {a.retailer_id for a in p.assessments} == {*(f"R{n:03d}" for n in range(1, 101))}
    for a in p.assessments:
        assert a.eligible == (a.exclusion_reasons == [])
        if a.retailer_id != DNC_RETAILER and a.retailer_id not in ("R025", "R082"):
            assert set(a.components) == {"due", "value", "stock_risk", "cross_sell"} and a.score is not None
    multi = next(a for a in p.assessments if a.retailer_id == RETAILER)
    assert set(multi.exclusion_reasons) == {"OPEN_COMPLAINT_ESCALATION", "RECENTLY_CALLED", "OUTSIDE_PREFERRED_WINDOW"}
    assert len(p.ranked) + len(p.excluded) == 100
    assert all(e["reason"] == e["reasons"][0] for e in p.excluded)


def test_same_input_always_produces_the_same_ranking(engine):
    runs = [plan(engine).as_dict() for _ in range(3)]
    assert runs[0] == runs[1] == runs[2]
    p = plan(engine)
    scored = [a for a in p.ranked if a.tier == "SCORE"]
    assert [(-a.score, a.retailer_id) for a in scored] == sorted((-a.score, a.retailer_id) for a in scored)
    assert [a.rank for a in p.ranked] == list(range(1, len(p.ranked) + 1))


def test_equal_scores_break_ties_by_retailer_id(engine):
    _wide_windows(engine, "R002", "R003", "R004")
    for r in ("R004", "R002", "R003"):
        scenario(engine, r, due=1, value=1, stock_risk=1, cross_sell=1)
    top = [a.retailer_id for a in plan(engine).ranked if a.score == 1.0]
    assert top == ["R002", "R003", "R004"]
