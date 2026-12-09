"""Module 9 - Call planner, implementing the Implementation Plan (page 8) exactly.

    Priority = 0.40*Due + 0.25*Value + 0.20*StockRisk + 0.15*CrossSell

Due        share of the retailer's SKUs with Days_Since_Last_Order >= 0.8 * Purchase_Frequency_Days
Value      Typical_Order_Value_INR, min-max normalised across ALL retailers: (v - min) / (max - min)
StockRisk  1 if any SKU the retailer normally buys is 'Low stock' at the mapped distributor, else 0
CrossSell  1 if a cross-sell survives purchase-history and inventory validation (recommend()), else 0

Scores use exact rational arithmetic (fractions.Fraction) and are rounded only for display, so the
same data always gives the same score and ranking. A dimension whose inputs are missing is reported
as None and contributes 0 (a missing input never creates score); it is listed in ``missing_inputs``.
Retailer-requested callbacks are scheduled FIRST, outside the score.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from fractions import Fraction
from typing import Any

from sqlalchemy import Engine, text

from config.business_rules import (CALLBACK_KIND_REQUESTED, CALLBACK_KIND_RETRY, COMPLAINT_ESCALATION_SOURCE,
                                   COOLDOWN_DAYS, DUE_THRESHOLD_FACTOR, PRIORITY_WEIGHTS, STOCK_RISK_LABELS)
from config.settings import DATE_FORMAT
from engine.clock import fmt_ts
from engine.db import connection_scope
from engine.recommendation import recommend
from engine.retailer_service import is_do_not_call

DIMENSIONS: tuple[str, ...] = ("due", "value", "stock_risk", "cross_sell")
_SCORE_DECIMALS = 10


@dataclass
class RetailerAssessment:
    """Everything the planner knows about one retailer for one planning slot."""

    retailer_id: str
    eligible: bool
    exclusion_reasons: list[str] = field(default_factory=list)
    components: dict[str, float | None] = field(default_factory=dict)      # each in [0, 1] or None (missing)
    contributions: dict[str, float] = field(default_factory=dict)          # weight * component
    score: float | None = None                                             # None only for DNC retailers
    missing_inputs: list[str] = field(default_factory=list)
    callback_due: bool = False
    retry_due: bool = False
    tier: str | None = None                                                # CALLBACK | SCORE (eligible only)
    rank: int | None = None                                                # 1-based, eligible only


@dataclass
class CallPlan:
    """assessments: every retailer. ranked: eligible retailers in call order. excluded: summary of the rest."""

    planning_datetime: str
    weights: dict[str, float]
    assessments: list[RetailerAssessment] = field(default_factory=list)
    ranked: list[RetailerAssessment] = field(default_factory=list)
    excluded: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _frac(x: float | int | str) -> Fraction:
    return Fraction(str(x))


def _weights() -> dict[str, Fraction]:
    if set(PRIORITY_WEIGHTS) != set(DIMENSIONS):
        raise ValueError(f"PRIORITY_WEIGHTS must have exactly the keys {DIMENSIONS}")
    w = {k: _frac(v) for k, v in PRIORITY_WEIGHTS.items()}
    if sum(w.values()) != 1:
        raise ValueError("PRIORITY_WEIGHTS must sum to 1")
    return w


def compute_priority(due: float | Fraction | None, value: float | Fraction | None,
                     stock_risk: float | Fraction | None, cross_sell: float | Fraction | None
                     ) -> tuple[float, dict[str, float]]:
    """Weighted priority from the four dimensions (None counts as 0). Returns (score, contributions)."""
    w = _weights()
    comps = {"due": due, "value": value, "stock_risk": stock_risk, "cross_sell": cross_sell}
    contrib = {k: w[k] * (_frac(v) if not isinstance(v, Fraction) and v is not None else (v or Fraction(0)))
               for k, v in comps.items()}
    total = sum(contrib.values(), Fraction(0))
    return round(float(total), _SCORE_DECIMALS), {k: round(float(c), _SCORE_DECIMALS) for k, c in contrib.items()}


def _as_date(d: date | str) -> date:
    return d if isinstance(d, date) and not isinstance(d, datetime) else datetime.strptime(d, DATE_FORMAT).date()


def _as_time(t: time | str) -> time:
    return t if isinstance(t, time) else datetime.strptime(t, "%H:%M").time()


def _window(w: str | None) -> tuple[time, time] | None:
    try:
        a, b = w.split("-")  # type: ignore[union-attr]
        return _as_time(a.strip()), _as_time(b.strip())
    except (ValueError, AttributeError):
        return None


def due_share(days_and_freq: list[int | None], freq: int | None) -> Fraction | None:
    """Share of SKUs with days >= DUE_THRESHOLD_FACTOR * freq. None if freq or every day value is missing."""
    known = [d for d in days_and_freq if d is not None]
    if not freq or freq <= 0 or not known:
        return None
    threshold = _frac(DUE_THRESHOLD_FACTOR) * freq
    return Fraction(sum(1 for d in known if d >= threshold), len(known))


def rank_call_list(plan_date: date | str, plan_time: time | str, engine: Engine | None = None) -> CallPlan:
    """Assess every retailer for (plan_date, plan_time) and rank the eligible ones.

    Exclusions (ALL applicable reasons are reported per retailer):
      DO_NOT_CALL; OPEN_COMPLAINT_ESCALATION; RECENTLY_CALLED (< COOLDOWN_DAYS x 24h ago, unless a
      retailer-requested callback or a no-answer retry is due); CALLBACK_SCHEDULED_LATER; RETRY_NOT_DUE;
      OUTSIDE_PREFERRED_WINDOW (start inclusive, end exclusive; a due retailer-requested callback overrides
      the window); MISSING_PREFERRED_WINDOW.
    Order: due retailer-requested callbacks first (earliest requested time, then ID), then by score
    descending, ties by retailer ID.
    """
    d, t = _as_date(plan_date), _as_time(plan_time)
    now = datetime.combine(d, t)
    now_s = fmt_ts(now)
    weights = _weights()
    plan = CallPlan(planning_datetime=now_s, weights={k: float(v) for k, v in weights.items()})

    with connection_scope(engine, None) as conn:
        retailers = conn.execute(text(
            "SELECT m.Retailer_ID, p.Preferred_Calling_Window, p.Typical_Order_Value_INR, p.Purchase_Frequency_Days "
            "FROM retailer_master m LEFT JOIN retailer_preferences p ON p.Retailer_ID = m.Retailer_ID "
            "ORDER BY m.Retailer_ID")).all()
        escalated = {r[0] for r in conn.execute(text(
            "SELECT DISTINCT retailer_id FROM escalations WHERE status = 'OPEN' AND source = :s"),
            {"s": COMPLAINT_ESCALATION_SOURCE})}
        recent = {r[0] for r in conn.execute(text(
            "SELECT DISTINCT retailer_id FROM calls WHERE started_at > :lo AND started_at <= :hi"),
            {"lo": fmt_ts(now - timedelta(days=COOLDOWN_DAYS)), "hi": now_s})}
        pending: dict[str, dict[str, list[str]]] = {}
        for rid, kind, when in conn.execute(text(
                "SELECT retailer_id, kind, requested_for FROM callbacks WHERE status = 'PENDING' ORDER BY requested_for")):
            pending.setdefault(rid, {}).setdefault(kind, []).append(when)
        history: dict[str, list[tuple[str, int | None]]] = {}
        for rid, sku, days in conn.execute(text(
                "SELECT Retailer_ID, SKU_ID, Days_Since_Last_Order FROM purchase_history ORDER BY Retailer_ID, SKU_ID")):
            history.setdefault(rid, []).append((sku, days))
        labels = {(r[0], r[1]): r[2] for r in conn.execute(text(
            "SELECT Distributor_ID, SKU_ID, Stock_Status FROM distributor_inventory"))}
        dist_of = {r[0]: r[1] for r in conn.execute(text("SELECT Retailer_ID, Distributor_ID FROM retailer_master"))}

        # Value: min-max normalisation over the WHOLE retailer population (independent of the time slot).
        vals = {rid: _frac(v) for rid, _w, v, _f in retailers if v is not None}
        lo, hi = (min(vals.values()), max(vals.values())) if vals else (None, None)

        for rid, window, typical, freq in retailers:
            a = RetailerAssessment(rid, eligible=False)
            reasons = a.exclusion_reasons
            if is_do_not_call(conn, rid):
                a.exclusion_reasons = ["DO_NOT_CALL"]   # no scoring, no data touched for opted-out retailers
                plan.assessments.append(a)
                continue

            # ---- the four dimensions (None = missing input)
            due = due_share([dd for _s, dd in history.get(rid, [])], freq)
            value = None if (rid not in vals or hi == lo) else (vals[rid] - lo) / (hi - lo)
            evaluable = [labels.get((dist_of[rid], s)) for s, _dd in history.get(rid, [])
                         if (dist_of[rid], s) in labels]
            stock_risk = None if not evaluable else Fraction(int(any(x in STOCK_RISK_LABELS for x in evaluable)))
            rec = recommend(rid, engine, now)
            if rec.status != "OK" or not rec.cross_sell_flag or any(s["reason"] == "NO_PURCHASE_FREQUENCY" for s in rec.skipped):
                cross = None
            else:
                cross = Fraction(int(any(i.kind == "CROSS_SELL" for i in rec.items)))
            raw = {"due": due, "value": value, "stock_risk": stock_risk, "cross_sell": cross}
            a.missing_inputs = [k for k, v in raw.items() if v is None]
            a.components = {k: (None if v is None else round(float(v), _SCORE_DECIMALS)) for k, v in raw.items()}
            a.score, a.contributions = compute_priority(due, value, stock_risk, cross)

            # ---- eligibility
            reqd = pending.get(rid, {}).get(CALLBACK_KIND_REQUESTED, [])
            retry = pending.get(rid, {}).get(CALLBACK_KIND_RETRY, [])
            a.callback_due = any(w <= now_s for w in reqd)
            a.retry_due = any(w <= now_s for w in retry)
            if rid in escalated:
                reasons.append("OPEN_COMPLAINT_ESCALATION")
            if rid in recent and not (a.callback_due or a.retry_due):
                reasons.append("RECENTLY_CALLED")
            if reqd and not a.callback_due:
                reasons.append("CALLBACK_SCHEDULED_LATER")
            if retry and not a.retry_due:
                reasons.append("RETRY_NOT_DUE")
            w = _window(window)
            if not a.callback_due:
                if w is None:
                    reasons.append("MISSING_PREFERRED_WINDOW")
                elif not (w[0] <= t < w[1]):
                    reasons.append("OUTSIDE_PREFERRED_WINDOW")
            a.eligible = not reasons
            plan.assessments.append(a)

        due_cb = {rid: min(w for w in p.get(CALLBACK_KIND_REQUESTED, []) if w <= now_s)
                  for rid, p in pending.items() if any(w <= now_s for w in p.get(CALLBACK_KIND_REQUESTED, []))}
    eligible = [a for a in plan.assessments if a.eligible]
    callbacks = sorted((a for a in eligible if a.callback_due), key=lambda a: (due_cb[a.retailer_id], a.retailer_id))
    scored = sorted((a for a in eligible if not a.callback_due), key=lambda a: (-(a.score or 0.0), a.retailer_id))
    for i, a in enumerate(callbacks + scored, start=1):
        a.rank, a.tier = i, ("CALLBACK" if a.callback_due else "SCORE")
        plan.ranked.append(a)
    plan.excluded = [{"retailer_id": a.retailer_id, "reason": a.exclusion_reasons[0],
                      "reasons": list(a.exclusion_reasons)} for a in plan.assessments if not a.eligible]
    return plan
