"""Business-rule constants for Phase 1 (deterministic engine).

Anything here that is NOT stated in the workbook / challenge brief is marked
ASSUMPTION or PROVISIONAL so it can be reviewed and replaced.
"""
from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------- identity
HONORIFIC_TOKENS: frozenset[str] = frozenset(
    {"ji", "sir", "mr", "mrs", "ms", "shri", "shree", "bhai", "sahab", "saheb", "madam", "bhaiya"})
GENERIC_BUSINESS_TOKENS: frozenset[str] = frozenset(
    {"traders", "trader", "store", "stores", "general", "kirana", "provisions", "provision",
     "daily", "needs", "mart", "mini", "enterprises", "enterprise", "agency", "agencies", "and",
     "shop", "super", "supermarket", "depot", "centre", "center", "house", "the"})

# Optional extra registered names per retailer ID (for example a Hindi trade name that is not a transliteration of the
# Latin name). Devanagari/Latin spellings of the registered name are already handled by engine/identity_matching.py.
# ASSUMPTION: empty by default; add entries only from a trusted source.
RETAILER_NAME_ALIASES: dict[str, tuple[str, ...]] = {}

# ---------------------------------------------------------------- products (ASSUMPTION: language aliases)
BRAND_ALIASES: dict[str, tuple[str, ...]] = {
    "Parachute": ("parachute",), "Saffola": ("saffola",), "Livon": ("livon",),
    "Set Wet": ("set wet", "setwet"), "Nihar": ("nihar",),
}
CATEGORY_ALIASES: dict[str, tuple[str, ...]] = {
    "Coconut oil": ("coconut oil", "nariyal ka tel", "nariyal tel", "nariyal", "coconut"),
    "Edible oil": ("edible oil", "cooking oil", "khane ka tel"),
    "Personal care": ("personal care",),
}
GENERIC_OIL_ALIASES: tuple[str, ...] = ("tel", "oil")  # -> Coconut oil OR Edible oil
GENERIC_OIL_CATEGORIES: tuple[str, ...] = ("Coconut oil", "Edible oil")
# keyword -> substring of Product_Name
PRODUCT_KEYWORDS: dict[str, str] = {
    "gold": "Gold", "active": "Active", "masala": "Masala Oats", "oats": "Oats", "oat": "Oats",
    "honey": "Honey", "shahad": "Honey", "peanut": "Peanut Butter", "serum": "Serum",
    "gel": "Hair Gel", "deodorant": "Deodorant", "deo": "Deodorant", "cream": "Hair Cream",
    "jasmine": "Jasmine", "chameli": "Jasmine", "aloe": "Aloe Vera", "advansed": "Advansed",
}
SMALLER_WORDS: frozenset[str] = frozenset({"chhota", "chota", "chhoti", "choti", "chhote", "small", "smaller"})
LARGER_WORDS: frozenset[str] = frozenset({"bada", "badi", "bade", "bara", "big", "large", "bigger", "larger"})

# ---------------------------------------------------------------- quantities
NUMBER_WORDS: dict[str, int] = {
    "zero": 0, "shunya": 0,
    "ek": 1, "one": 1, "do": 2, "two": 2, "teen": 3, "three": 3, "char": 4, "chaar": 4, "four": 4,
    "paanch": 5, "panch": 5, "five": 5, "chhe": 6, "chhah": 6, "six": 6, "saat": 7, "seven": 7,
    "aath": 8, "eight": 8, "nau": 9, "nine": 9, "das": 10, "ten": 10, "gyarah": 11, "eleven": 11,
    "barah": 12, "twelve": 12, "terah": 13, "thirteen": 13, "chaudah": 14, "fourteen": 14,
    "pandrah": 15, "pandra": 15, "fifteen": 15, "solah": 16, "sixteen": 16, "satrah": 17,
    "seventeen": 17, "atharah": 18, "eighteen": 18, "unnis": 19, "nineteen": 19, "bees": 20,
    "twenty": 20, "pachchis": 25, "pachis": 25, "pacchis": 25, "tees": 30, "thirty": 30,
    "chalis": 40, "forty": 40, "pachas": 50, "fifty": 50, "saath": 60, "sixty": 60,
    "sattar": 70, "seventy": 70, "assi": 80, "eighty": 80, "nabbe": 90, "ninety": 90,
}
AMBIGUOUS_NUMBER_WORDS: frozenset[str] = frozenset({"do", "ek"})  # also ordinary Hindi words
FRACTION_WORDS: dict[str, float] = {"dedh": 1.5, "dhai": 2.5, "dhaai": 2.5, "adhai": 2.5, "aadha": 0.5, "adha": 0.5}
DOZEN_WORDS: frozenset[str] = frozenset({"dozen", "darjan", "dozens"})
HUNDRED_WORDS: frozenset[str] = frozenset({"sau", "hundred"})
DOZEN_SIZE: int = 12  # stated in the brief
BOX_WORDS: frozenset[str] = frozenset(
    {"box", "boxes", "peti", "petti", "carton", "cartons", "case", "cases", "dabba", "dabbe",
     "bora", "crate", "crates", "bundle", "tray"})
VAGUE_WORDS: frozenset[str] = frozenset(
    {"few", "thode", "thoda", "thodi", "kuch", "some", "couple", "several", "more", "zyada",
     "jyada", "extra", "bahut", "lots", "many"})
LITRE_WORDS: frozenset[str] = frozenset({"litre", "litres", "liter", "liters", "ltr", "ltrs", "lit", "l"})
MEASURE_WORDS: frozenset[str] = frozenset({"ml", "g", "gm", "gms", "gram", "grams", "kg", "kgs", "kilo"})
PIECE_WORDS: frozenset[str] = frozenset(
    {"piece", "pieces", "pc", "pcs", "unit", "units", "bottle", "bottles", "pack", "packs",
     "packet", "packets", "sachet", "sachets", "nag", "pis"})
SAME_WORDS: frozenset[str] = frozenset({"same", "wahi", "wohi", "jitna", "barabar", "identical"})
DOUBLE_WORDS: frozenset[str] = frozenset({"double", "dugna", "doguna", "dugni", "twice"})
LAST_TIME_PHRASES: tuple[str, ...] = (
    "last time", "pichhli baar", "pichli baar", "pichhle baar", "previous", "pehle", "as before",
    "last order", "pichhla", "pichla")
LITRE_SELLING_UNIT: str = "1-litre pack"  # README: Saffola Gold = 1-litre packs; 10 litres = 10 units

# ---------------------------------------------------------------- inventory / orders
RESERVATION_ACTIVE_STATUSES: tuple[str, ...] = ("HELD", "CONFIRMED")
RESERVATION_CONFIRMED: str = "CONFIRMED"
RESERVATION_HELD: str = "HELD"
RESERVATION_RELEASED: str = "RELEASED"
CART_OPEN: str = "OPEN"
CART_CONFIRMED: str = "CONFIRMED"
CART_CANCELLED: str = "CANCELLED"
CURRENCY: str = "INR"
PRICING_BASIS: str = "Distributor_Billing_Price_INR"  # never MRP
LOW_STOCK_LABEL: str = "Low stock"

# ---------------------------------------------------------------- recommendation
STOCK_SAFETY_GROWTH_FACTOR: float = 1.2  # from the Phase 1 brief formula
# flag text (Retailer_Preferences.Cross_Sell_Opportunity) -> rule. `history` = what the
# retailer must already have bought for the flag to be considered valid; `target` = SKUs to pitch.
# Filters are Product_Master attribute -> allowed values (no hard-coded SKU ids).
CROSS_SELL_RULES: dict[str, dict[str, dict[str, Any]]] = {
    "Saffola Gold replenishment": {
        "history": {"Product_Name": ["Saffola Gold"]}, "target": {"Product_Name": ["Saffola Gold"]}},
    "Parachute 200 ml to 500 ml trade-up": {
        "history": {"Product_Name": ["Parachute Coconut Oil"], "Pack_Size": ["200 ml"]},
        "target": {"Product_Name": ["Parachute Coconut Oil"], "Pack_Size": ["500 ml"]}},
    "Livon / Set Wet personal care cross-sell": {
        "history": {"Brand": ["Livon", "Set Wet"]}, "target": {"Brand": ["Livon", "Set Wet"]}},
    "Saffola Oats cross-sell": {
        "history": {"Product_Name": ["Saffola Oats"]}, "target": {"Product_Name": ["Saffola Oats"]}},
}
NO_CROSS_SELL_FLAG: str = "No clear opportunity"
MAX_CROSS_SELLS_PER_CALL: int = 1

# ---------------------------------------------------------------- operations
CALL_OUTCOMES: tuple[str, ...] = (
    "ORDER_PLACED", "NO_ORDER", "CALLBACK_SCHEDULED", "ESCALATED", "DO_NOT_CALL",
    "WRONG_PERSON", "NOT_REACHED", "OTHER")
COMPLAINT_CATEGORIES: tuple[str, ...] = ("WRONG_QUANTITY", "DAMAGED", "LATE_DELIVERY", "PRICING", "OTHER")
ESCALATION_SOURCES: tuple[str, ...] = ("COMPLAINT", "HUMAN_REQUEST", "OTHER")

# ---------------------------------------------------------------- call planner
# Source: Marico AI Telecalling Implementation Plan, page 8 (supplied by the user).
#   Priority = 0.40*Due + 0.25*Value + 0.20*StockRisk + 0.15*CrossSell
# There is deliberately NO callback term: retailer-requested callbacks are scheduled first, outside the score.
PRIORITY_WEIGHTS: dict[str, float] = {"due": 0.40, "value": 0.25, "stock_risk": 0.20, "cross_sell": 0.15}
DUE_THRESHOLD_FACTOR: float = 0.8        # SKU is "due" when Days_Since_Last_Order >= 0.8 * Purchase_Frequency_Days
STOCK_RISK_LABELS: tuple[str, ...] = ("Low stock",)  # Stock_Status values that count as "low stock"
COOLDOWN_DAYS: int = 3                   # skip retailers called less than 3 x 24h before the planning time
NO_ANSWER_MAX_RETRIES: int = 2           # retries after the first unanswered attempt
NO_ANSWER_RETRY_GAP_HOURS: int = 2       # gap between attempts; the retry must fall inside the preferred window
CALLBACK_KIND_REQUESTED: str = "RETAILER_REQUESTED"  # asked for by the retailer -> scheduling priority
CALLBACK_KIND_RETRY: str = "NO_ANSWER_RETRY"         # system retry after no answer -> no priority, cooldown-exempt
COMPLAINT_ESCALATION_SOURCE: str = "COMPLAINT"       # only these OPEN escalations exclude a retailer
