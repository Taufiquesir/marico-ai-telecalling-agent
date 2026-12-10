"""Deterministic safety nets that do not depend on the LLM.

* consent classification (the only source of "explicit yes")
* do-not-call phrase detection
* retailer-text sanitising (untrusted input) and log redaction
* grounding check: money amounts / order IDs in a reply must come from tool results
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from config.settings import AGENT_MAX_MESSAGE_CHARS

EXPLICIT_YES, AMBIGUOUS, HOLD, NO, CANCEL, CHANGE, OTHER = (
    "EXPLICIT_YES", "AMBIGUOUS", "HOLD", "NO", "CANCEL", "CHANGE", "OTHER")


@dataclass(frozen=True)
class ConsentSignal:
    """Python's reading of the retailer's reply to 'shall I place this order?'."""

    kind: str
    utterance: str

    @property
    def explicit_yes(self) -> bool:
        return self.kind == EXPLICIT_YES


_YES = frozenset("haan han haa haanji yes yeah yep confirm confirmed pakka bilkul".split())
_HOLD_TOKENS = frozenset("rukiye ruko ruk rukna wait hold pause".split())
_HOLD_PHRASES = ("ek minute", "one minute", "ek second", "one second", "thodi der", "just a minute", "just a moment")
_CANCEL = frozenset("cancel radd".split())
_NO = frozenset("nahi nahin no nope".split())
_NO_PHRASES = ("mat karo", "mat kijiye", "mat karna", "do not", "don't", "dont", "nahi chahiye", "nahi karna")
_CHANGE = frozenset("change badal badlo badliye badalna quantity update add hata hatao remove instead zyada kam".split())
_CHANGE_PHRASES = ("ki jagah", "aur add", "kam kar", "zyada kar")
_CONDITIONAL = frozenset("lekin magar but however".split())


def classify_confirmation(text: str) -> ConsentSignal:
    """Classify a reply made while the agent is waiting for explicit confirmation.

    Only clear affirmatives ("haan confirm kar dijiye", "yes", "bilkul") are EXPLICIT_YES.
    "theek hai", "ok", "hmm", silence, questions and conditional answers are AMBIGUOUS. Hold / no /
    cancel / change words always win over an affirmative ("haan, but rukiye" is HOLD).
    """
    raw = text or ""
    low = raw.lower().replace("’", "'")
    tokens = re.findall(r"[a-z']+", low)
    if not tokens:
        return ConsentSignal(AMBIGUOUS, raw)
    tset = set(tokens)
    if tset & _HOLD_TOKENS or any(p in low for p in _HOLD_PHRASES):
        return ConsentSignal(HOLD, raw)
    if tset & _CANCEL:
        return ConsentSignal(CANCEL, raw)
    if tset & _NO or any(p in low for p in _NO_PHRASES):
        return ConsentSignal(NO, raw)
    if tset & _CHANGE or any(p in low for p in _CHANGE_PHRASES):
        return ConsentSignal(CHANGE, raw)
    if "?" in raw or tset & _CONDITIONAL:
        return ConsentSignal(AMBIGUOUS, raw)
    if tset & _YES:
        return ConsentSignal(EXPLICIT_YES, raw)
    return ConsentSignal(AMBIGUOUS, raw)


_DNC_PATTERNS = [re.compile(p) for p in (
    r"do not call", r"don'?t call", r"stop calling", r"never call", r"remove (my|this) number", r"remove me from",
    r"(dobara|dubara|phir|kabhi|dobaara|dubaara).{0,25}(call|phone|fone?).{0,15}(mat|nahi|na)\b",
    r"(call|phone|fone?).{0,15}(mat|nahi)\s*(karna|kariye|kijiye|karo|karein).{0,20}(dobara|dubara|phir|kabhi|hamesha)",
    r"(call|phone|fone?)\s*(band|mat)\s*(karo|kijiye|kariye|kar do|karna)\b.*(hamesha|kabhi|dobara|phir)",
    r"number\s*(hata|delete|remove)", r"\bdnc\b", r"mujhe\s*(call|phone)\s*mat",
)]


def detect_dnc(text: str) -> bool:
    """True when the retailer clearly asks never to be called again."""
    low = (text or "").lower().replace("’", "'")
    return any(p.search(low) for p in _DNC_PATTERNS)


_WRONG_PERSON_PATTERNS = [re.compile(p) for p in (
    # English / Hinglish (Roman)
    r"\b(wrong|rong|wrng)\s*(number|no|nambar|nmbr)\b", r"\b(galat|ghalat|galt)\s*(number|nambar|no|jagah|jagha|jagah par)\b",
    r"\bnumber\s*(galat|ghalat|wrong)\b", r"\byou\s*(have\s*)?(dialled|dialed|called)\s*(the\s*)?wrong\b",
    r"\bnot\s*(the|this)\s*(shop|store|owner|shopkeeper|retailer|person|number)\b", r"\bi\s*(am|m)\s*not\s*(the\s*)?(owner|shopkeeper|retailer)\b",
    r"\b(main|mai|mein|me)\s*(wo|woh|vo|voh|wahi|vahi)\s*(nahi|nahin|nhi)\s*(hoon|hun|hu|hoo|hu)\b", r"\b(yahan|yaha|yahaan|idhar)\s*(koi\s*)?.{0,30}\b(nahi|nahin|nhi)\s*(rehta|rahta|rehti|rahti)\b",
    r"\bis\s*naam\s*(ka|ki|ke)\s*(koi|dukan|shop|store)\s*.{0,15}\b(nahi|nahin|nhi)\b", r"\bkoi\s*.{0,25}\b(nahi|nahin|nhi)\s*(rehta|rahta|yahan|yaha)\b",
    # Devanagari
    r"(गलत|ग़लत|रॉन्ग|रोंग|रोन्ग)\s*(नंबर|नम्बर|नबर|जगह)", r"(नंबर|नम्बर)\s*(गलत|ग़लत)",
    r"(मैं|मै|में|हम)\s*(वो|वह|वोह)\s*(नहीं|नही)\s*(हूं|हूँ|हु|हैं|हूँ)", r"(आपने|आपका)\s*(गलत|ग़लत)", r"(इस\s*नाम\s*का|यहां|यहाँ|यहा)\s*.{0,25}(कोई|कोइ)\s*.{0,25}(नहीं|नही)\s*(रहता|रहती)",
    r"(मैं|मै|में)\s*(दुकान\s*का\s*)?(दुकान|मालिक|दुकानदार|रिटेलर)\s*(नहीं|नही)",
    r"\b(main|mai|mein)\s*(dukan\s*ka\s*)?(malik|dukandar|dukaan)\s*(nahi|nahin|nhi)\b",
)]


def detect_wrong_person(text: str) -> bool:
    """True only when the person CLEARLY says this is a wrong number / not the shop or owner.

    A name that merely fails to match (or was misheard) is not enough: only an explicit statement by the person
    counts. The language model's say-so is never trusted for this.
    """
    low = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", (text or "")).replace("’", "'").casefold()).strip()
    return any(p.search(low) for p in _WRONG_PERSON_PATTERNS)


def sanitize_retailer_text(text: str) -> str:
    """Retailer text is untrusted: drop control chars, cap length, neutralise angle brackets so it
    cannot forge the markup the prompt uses to separate retailer speech from system information."""
    clean = "".join(c for c in (text or "") if c == "\n" or c == "\t" or c.isprintable())
    clean = clean.replace("<", "‹").replace(">", "›").strip()
    return clean[:AGENT_MAX_MESSAGE_CHARS]


_SECRET_RE = re.compile(r"sk-ant-[A-Za-z0-9_\-]+")
_LONG_DIGITS = re.compile(r"\b\d{8,}\b")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def redact(text: str) -> str:
    """Mask secrets, long digit runs (phone-like) and e-mail addresses before logging."""
    return _EMAIL.sub("[email]", _LONG_DIGITS.sub("[num]", _SECRET_RE.sub("[secret]", text or "")))


_AMOUNT = re.compile(
    r"(?:₹|rs\.?|inr|rupees?|rupay[ae]?)\s*([\d,]+(?:\.\d+)?)|([\d,]+(?:\.\d+)?)\s*(?:rupees?|rupay[ae]?|rs\b\.?|/-)",
    re.IGNORECASE)
_ORDER_ID = re.compile(r"\bORD-\d{3,}\b")


def _norm_amount(s: str) -> float:
    return float(s.replace(",", ""))


def grounding_violations(reply: str, allowed_amounts: set[float], allowed_order_ids: set[str]) -> list[str]:
    """Money amounts and order IDs in the reply that no tool result ever produced.

    The model may only repeat prices/totals/order IDs returned by tools; anything else is invented.
    """
    bad: list[str] = []
    for m in _AMOUNT.finditer(reply or ""):
        amt = _norm_amount(m.group(1) or m.group(2))
        if not any(abs(amt - a) < 0.005 for a in allowed_amounts):
            bad.append(f"amount:{amt:g}")
    for oid in _ORDER_ID.findall(reply or ""):
        if oid not in allowed_order_ids:
            bad.append(f"order_id:{oid}")
    return bad
