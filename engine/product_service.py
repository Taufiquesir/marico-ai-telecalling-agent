"""Module 2 - Product service: SKU lookup and alias-aware search that never guesses."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import Connection, Engine, text

from config.business_rules import (BRAND_ALIASES, CATEGORY_ALIASES, GENERIC_OIL_ALIASES,
                                   GENERIC_OIL_CATEGORIES, LARGER_WORDS, PRODUCT_KEYWORDS,
                                   SMALLER_WORDS)
from engine.db import connection_scope


@dataclass(frozen=True)
class Product:
    """One Product_Master row."""

    sku_id: str
    brand: str
    product_name: str
    pack_size: str
    category: str
    mrp_inr: float
    billing_price_inr: float  # Distributor_Billing_Price_INR - the ONLY price used for billing
    selling_unit: str
    moq_units: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ProductSearchResult:
    """status: MATCH (exactly one candidate) | AMBIGUOUS (several) | NO_MATCH.

    ``requires_confirmation`` is True when the match leaned on a relative word ("chhota") or alias,
    so the agent should read the SKU back before using it.
    """

    status: str
    candidates: list[Product] = field(default_factory=list)
    query: str = ""
    matched_on: list[str] = field(default_factory=list)
    unmatched_tokens: list[str] = field(default_factory=list)
    requires_confirmation: bool = False

    @property
    def product(self) -> Product | None:
        return self.candidates[0] if self.status == "MATCH" else None


_COLUMNS = ("SKU_ID, Brand, Product_Name, Pack_Size, Category, MRP_INR, "
            "Distributor_Billing_Price_INR, Selling_Unit, MOQ_Units")


def _row_to_product(r: Any) -> Product:
    return Product(r[0], r[1], r[2], r[3], r[4], float(r[5]), float(r[6]), r[7], int(r[8]))


def get_product_by_sku(sku_id: str, engine: Engine | None = None,
                       conn: Connection | None = None) -> Product | None:
    """Exact SKU_ID lookup (case-sensitive, no trimming). Returns None if unknown."""
    if not isinstance(sku_id, str):
        return None
    with connection_scope(engine, conn) as c:
        row = c.execute(text(f"SELECT {_COLUMNS} FROM product_master WHERE SKU_ID = :s"), {"s": sku_id}).first()
    return _row_to_product(row) if row else None


def _all_products(engine: Engine | None) -> list[Product]:
    with connection_scope(engine, None) as c:
        return [_row_to_product(r) for r in c.execute(text(f"SELECT {_COLUMNS} FROM product_master ORDER BY SKU_ID"))]


_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ml|millilitres?|milliliters?|litres?|liters?|ltrs?|lit|l|g|gm|gms|grams?|kgs?|kilo)\b")


def parse_pack_size(text_: str) -> tuple[str, float] | None:
    """'500 ml' -> ('volume', 500.0); '1 litre' -> ('volume', 1000.0); '1 kg' -> ('weight', 1000.0)."""
    m = _SIZE_RE.search(text_.lower())
    if not m:
        return None
    value, unit = float(m.group(1)), m.group(2)
    if unit.startswith(("ml", "milli")):
        return "volume", value
    if unit.startswith(("l", "lit")):
        return "volume", value * 1000
    if unit.startswith(("kg", "kilo")):
        return "weight", value * 1000
    return "weight", value


def _normalise(q: str) -> str:
    q = q.lower().replace("&", " ")
    q = re.sub(r"(\d)([a-z])", r"\1 \2", q)  # 500ml -> 500 ml
    return re.sub(r"[^a-z0-9. ]+", " ", q)


def _consume(phrase: str, s: str) -> tuple[bool, str]:
    new = re.sub(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", " ", s)
    return new != s, new


def search_products(query: str, engine: Engine | None = None) -> ProductSearchResult:
    """Find SKUs from free text (names, brands, Hindi/English aliases, pack sizes).

    Constraints recognised from the query are ANDed together. A single survivor is a MATCH; more
    than one is AMBIGUOUS and every candidate is returned - the engine never picks one for you.
    Relative size words ("chhota"/"bada") keep the smallest/largest pack within each comparable
    family (volume vs weight) and always set ``requires_confirmation``.
    """
    if not isinstance(query, str) or not query.strip():
        return ProductSearchResult("NO_MATCH", query=str(query))
    products = _all_products(engine)
    by_id = {p.sku_id.lower(): p for p in products}
    s = _normalise(query).strip()
    if s in by_id:
        return ProductSearchResult("MATCH", [by_id[s]], query, [f"sku_id={s.upper()}"])

    matched: list[str] = []
    brands: set[str] = set()
    categories: set[str] = set()
    name_parts: set[str] = set()
    relative: str | None = None
    confirm = False

    for brand, aliases in BRAND_ALIASES.items():
        for a in sorted(aliases, key=len, reverse=True):
            hit, s = _consume(a, s)
            if hit:
                brands.add(brand); matched.append(f"brand={brand}")
    for cat, aliases in CATEGORY_ALIASES.items():
        for a in sorted(aliases, key=len, reverse=True):
            hit, s = _consume(a, s)
            if hit:
                categories.add(cat); matched.append(f"category={cat}")
                confirm = confirm or a not in (cat.lower(),)
    size = parse_pack_size(s)
    if size:
        s = _SIZE_RE.sub(" ", s, count=1)
        matched.append(f"pack_size={size[1]:g}{'ml' if size[0] == 'volume' else 'g'}")
    for kw, part in PRODUCT_KEYWORDS.items():
        hit, s = _consume(kw, s)
        if hit:
            name_parts.add(part); matched.append(f"name~{part}")
    if not categories:
        for a in GENERIC_OIL_ALIASES:
            hit, s = _consume(a, s)
            if hit:
                categories.update(GENERIC_OIL_CATEGORIES); matched.append("category=oil(generic)")
                confirm = True
    for w in re.findall(r"[a-z]+", s):
        if w in SMALLER_WORDS:
            relative = "smaller"
        elif w in LARGER_WORDS:
            relative = "larger"
    if relative:
        matched.append(f"relative_size={relative}")
        confirm = True
        s = re.sub("|".join(rf"(?<![a-z]){w}(?![a-z])" for w in SMALLER_WORDS | LARGER_WORDS), " ", s)

    if not (brands or categories or name_parts or size or relative):
        return ProductSearchResult("NO_MATCH", query=query, unmatched_tokens=re.findall(r"[a-z0-9.]+", s))
    if relative and not (brands or categories or name_parts):
        return ProductSearchResult("NO_MATCH", query=query, matched_on=matched,
                                   unmatched_tokens=["relative size needs a product or brand"])

    def keep(p: Product) -> bool:
        if brands and p.brand not in brands:
            return False
        if categories and p.category not in categories:
            return False
        if any(part.lower() not in p.product_name.lower() for part in name_parts):
            return False
        if size and parse_pack_size(p.pack_size) != size:
            return False
        return True

    cands = [p for p in products if keep(p)]
    if relative and cands:
        fam: dict[str, list[Product]] = {}
        for p in cands:
            ps = parse_pack_size(p.pack_size)
            fam.setdefault(ps[0] if ps else "?", []).append(p)
        picked: list[Product] = []
        for members in fam.values():
            sizes = [parse_pack_size(p.pack_size)[1] if parse_pack_size(p.pack_size) else 0 for p in members]
            target = min(sizes) if relative == "smaller" else max(sizes)
            picked += [p for p, z in zip(members, sizes) if z == target]
        cands = sorted(picked, key=lambda p: p.sku_id)

    leftover = [w for w in re.findall(r"[a-z0-9.]+", s)]
    status = "NO_MATCH" if not cands else ("MATCH" if len(cands) == 1 else "AMBIGUOUS")
    return ProductSearchResult(status, cands, query, matched, leftover, confirm and status != "NO_MATCH")
