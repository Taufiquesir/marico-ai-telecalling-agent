"""Module 3 - Quantity parser: free text -> whole sellable units, or an explicit refusal to guess.

Statuses
  OK                  quantity is a positive whole number of sellable units
  NEEDS_CLARIFICATION the text is understandable but not safely convertible (box, "a few", litres...)
  REJECTED            the text is invalid (zero, negative, fractional units, unknown SKU)
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy import Engine, text

from config.business_rules import (AMBIGUOUS_NUMBER_WORDS, BOX_WORDS, DOUBLE_WORDS, DOZEN_SIZE,
                                   DOZEN_WORDS, FRACTION_WORDS, HUNDRED_WORDS, LAST_TIME_PHRASES,
                                   LITRE_SELLING_UNIT, LITRE_WORDS, MEASURE_WORDS, NUMBER_WORDS,
                                   PIECE_WORDS, SAME_WORDS, VAGUE_WORDS)
from engine.db import connection_scope
from engine.product_service import get_product_by_sku

OK, NEEDS_CLARIFICATION, REJECTED = "OK", "NEEDS_CLARIFICATION", "REJECTED"
_DIGITS = re.compile(r"\d+(?:\.\d+)?$")


@dataclass(frozen=True)
class ParsedQuantity:
    """Result of parse_quantity. ``quantity`` is set only when status == OK."""

    status: str
    quantity: int | None
    code: str
    message: str
    raw_text: str
    interpretation: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _res(status: str, raw: str, code: str, msg: str, qty: int | None = None, interp: str = "") -> ParsedQuantity:
    return ParsedQuantity(status, qty, code, msg, raw, interp)


def _tokenise(raw: str) -> list[str]:
    s = raw.lower().strip()
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", s)            # 1,000 -> 1000
    s = re.sub(r"(?<![\w.])-\s*(?=\d)", " minus ", s)    # -5 -> minus 5
    s = re.sub(r"(\d)([a-z])", r"\1 \2", s)              # 10pcs -> 10 pcs
    return re.findall(r"[a-z]+|\d+(?:\.\d+)?", s)


def _number_hits(tokens: list[str]) -> list[tuple[float, int, int]]:
    """Find number expressions -> (value, first_token_index, last_token_index_exclusive)."""
    hits: list[tuple[float, int, int]] = []
    i, n = 0, len(tokens)
    while i < n:
        t = tokens[i]
        nxt = tokens[i + 1] if i + 1 < n else ""
        base: float | None = None
        if _DIGITS.match(t):
            base = float(t)
        elif t in NUMBER_WORDS:
            ambiguous = t in AMBIGUOUS_NUMBER_WORDS
            followed = nxt in DOZEN_WORDS or nxt in HUNDRED_WORDS or nxt in PIECE_WORDS \
                or nxt in LITRE_WORDS or nxt in MEASURE_WORDS
            if not ambiguous or followed or n == 1:  # "do"/"ek" are also ordinary Hindi words
                base = float(NUMBER_WORDS[t])
        elif t in FRACTION_WORDS and (nxt in DOZEN_WORDS or nxt in HUNDRED_WORDS):
            base = FRACTION_WORDS[t]
        elif t in DOZEN_WORDS or t in HUNDRED_WORDS:
            base = 1.0
            hits.append((base * (DOZEN_SIZE if t in DOZEN_WORDS else 100), i, i + 1))
            i += 1
            continue
        if base is None:
            i += 1
            continue
        end, value = i + 1, base
        if nxt in DOZEN_WORDS:
            value, end = base * DOZEN_SIZE, i + 2
        elif nxt in HUNDRED_WORDS:
            value, end = base * 100, i + 2
        hits.append((value, i, end))
        i = end
    return hits


def _last_order_quantity(sku_id: str | None, retailer_id: str | None, engine: Engine | None) -> int | None:
    if not (sku_id and retailer_id):
        return None
    with connection_scope(engine, None) as c:
        v = c.execute(text("SELECT Last_Order_Quantity_Units FROM purchase_history "
                           "WHERE Retailer_ID = :r AND SKU_ID = :s ORDER BY Order_Date DESC LIMIT 1"),
                      {"r": retailer_id, "s": sku_id}).scalar()
    return int(v) if v is not None else None


def parse_quantity(text_: str, sku_id: str | None = None, retailer_id: str | None = None,
                   last_quantity: int | None = None, engine: Engine | None = None) -> ParsedQuantity:
    """Convert what the retailer said into a whole number of sellable units.

    Args:
        text_: utterance fragment, e.g. "das", "dedh dozen", "dhai sau", "double of last time".
        sku_id: SKU the quantity applies to (needed for litre handling and unit checks).
        retailer_id / last_quantity: source of "last time" for relative phrases. ``last_quantity``
            wins; otherwise it is read from Purchase_History for (retailer_id, sku_id).
    """
    raw = text_ if isinstance(text_, str) else ""
    tokens = _tokenise(raw)
    if not tokens:
        return _res(NEEDS_CLARIFICATION, raw, "EMPTY", "No quantity heard; ask how many units.")
    joined = " ".join(tokens)
    tset = set(tokens)

    if "minus" in tset or "negative" in tset:
        return _res(REJECTED, raw, "NEGATIVE", "Quantity cannot be negative.")
    if tset & BOX_WORDS:
        return _res(NEEDS_CLARIFICATION, raw, "UNIT_CONVERSION_UNKNOWN",
                    "Box/peti/carton quantities cannot be converted: no pack-conversion data exists. "
                    "Ask for the number of individual units.")
    if tset & VAGUE_WORDS:
        return _res(NEEDS_CLARIFICATION, raw, "VAGUE_QUANTITY",
                    "Quantity is vague ('a few', 'more'...). Ask for an exact number of units.")

    hits = _number_hits(tokens)
    mentions_last = any(p in joined for p in LAST_TIME_PHRASES)
    factor = 2 if tset & DOUBLE_WORDS else (1 if tset & SAME_WORDS else None)
    if factor is not None and not (mentions_last or len(tokens) <= 3):
        factor = None if hits else factor
    if factor is not None:
        if hits:
            return _res(NEEDS_CLARIFICATION, raw, "CONFLICTING_QUANTITY",
                        "Both a number and 'same/double of last time' were given; ask which one.")
        last = last_quantity if last_quantity is not None else _last_order_quantity(sku_id, retailer_id, engine)
        if last is None or last <= 0:
            return _res(NEEDS_CLARIFICATION, raw, "NO_HISTORY",
                        "No previous order quantity is known for this SKU; ask for an exact number.")
        word = "double" if factor == 2 else "same"
        return _res(OK, raw, "OK_RELATIVE", f"{word} as last time ({last})", last * factor,
                    f"{word} of last order quantity {last}")

    if not hits:
        return _res(NEEDS_CLARIFICATION, raw, "NO_QUANTITY", "No recognisable quantity; ask again.")
    if len(hits) > 1:
        return _res(NEEDS_CLARIFICATION, raw, "MULTIPLE_NUMBERS",
                    "More than one number heard (pack size vs quantity?); ask for the unit count.")

    value, _, end = hits[0]
    unit = tokens[end] if end < len(tokens) else ""
    if unit in MEASURE_WORDS:
        return _res(NEEDS_CLARIFICATION, raw, "UNIT_AMBIGUOUS",
                    "ml/g/kg looks like a pack size, not a count; ask how many units.")
    if value == 0:
        return _res(REJECTED, raw, "ZERO", "Quantity must be greater than zero.")
    if value < 0:
        return _res(REJECTED, raw, "NEGATIVE", "Quantity cannot be negative.")

    if unit in LITRE_WORDS:
        product = get_product_by_sku(sku_id, engine) if sku_id else None
        if sku_id and product is None:
            return _res(REJECTED, raw, "UNKNOWN_SKU", f"Unknown SKU {sku_id!r}.")
        if product is None or product.selling_unit != LITRE_SELLING_UNIT:
            return _res(NEEDS_CLARIFICATION, raw, "LITRE_AMBIGUOUS",
                        "A litre quantity is only convertible for 1-litre-pack SKUs; "
                        "ask for the number of packs.")
        interp = f"{value:g} litres of a 1-litre pack = {value:g} units (README unit rule)"
    else:
        interp = "count of sellable units"
        if sku_id and get_product_by_sku(sku_id, engine) is None:
            return _res(REJECTED, raw, "UNKNOWN_SKU", f"Unknown SKU {sku_id!r}.")

    if value != int(value):
        return _res(REJECTED, raw, "FRACTIONAL",
                    f"{value:g} is not a whole number of units; every catalogue SKU is sold in whole units.")
    return _res(OK, raw, "OK", f"{int(value)} units", int(value), interp)
