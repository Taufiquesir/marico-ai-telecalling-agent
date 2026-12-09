"""Module 1 - Retailer service: context lookup, DNC status and identity verification."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, Engine, text

from config.business_rules import GENERIC_BUSINESS_TOKENS, HONORIFIC_TOKENS
from config.settings import DNC_YES
from engine.clock import fmt_ts, utc_now
from engine.db import connection_scope, write_transaction, default_engine


@dataclass(frozen=True)
class RetailerContext:
    """What the agent may know about a retailer at this point of the call.

    Before identity verification only ``retailer_id``, name, language and DNC status are
    populated. ``profile``/``preferences``/``purchase_history`` stay ``None`` until verified.
    """

    found: bool
    retailer_id: str
    retailer_name: str | None = None
    preferred_language: str | None = None
    do_not_call: bool = False
    identity_verified: bool = False
    profile: dict[str, Any] | None = None
    distributor_id: str | None = None
    preferences: dict[str, Any] | None = None
    purchase_history: list[dict[str, Any]] | None = None

    @property
    def callable(self) -> bool:
        """True only for a known retailer who has not opted out."""
        return self.found and not self.do_not_call

    def as_dict(self) -> dict[str, Any]:
        return asdict(self) | {"callable": self.callable}


@dataclass(frozen=True)
class IdentityResult:
    """Outcome of verify_identity. ``verified`` is True only for status VERIFIED."""

    verified: bool
    status: str  # VERIFIED | NAME_MISMATCH | UNKNOWN_RETAILER | EMPTY_NAME | CALL_MISMATCH
    retailer_id: str
    message: str


def is_do_not_call(conn: Connection, retailer_id: str) -> bool:
    """Effective DNC: workbook flag is 'Yes' OR retailer is in the dnc_registry (consent withdrawn live).

    The registry exists because re-importing the workbook would otherwise overwrite a DNC the
    retailer gave us during a call.
    """
    row = conn.execute(text(
        "SELECT (SELECT Do_Not_Call_Flag FROM retailer_preferences WHERE Retailer_ID = :r), "
        "EXISTS(SELECT 1 FROM dnc_registry WHERE retailer_id = :r)"), {"r": retailer_id}).one()
    return row[0] == DNC_YES or bool(row[1])


def _tokens(name: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().casefold()
    return re.findall(r"[a-z0-9]+", folded)


def names_match(stated: str, actual: str) -> bool:
    """Deterministic, conservative name check.

    Honorifics (ji, sir...) and generic business words (traders, store...) are ignored on the
    stated side; at least one distinctive word must remain and EVERY remaining word must appear in
    the registered name. "Sharma ji" matches "Sharma Traders"; "Gupta Traders" and "Traders" do not.
    No fuzzy matching: a mis-heard name fails safe (the agent re-asks).
    """
    actual_tokens = set(_tokens(actual))
    meaningful = [t for t in _tokens(stated) if t not in HONORIFIC_TOKENS and t not in GENERIC_BUSINESS_TOKENS]
    return bool(meaningful) and all(t in actual_tokens for t in meaningful)


def _fetch_retailer(conn: Connection, retailer_id: str) -> dict[str, Any] | None:
    # Exact match only: no trimming, no case folding (SQLite '=' on TEXT is case-sensitive).
    row = conn.execute(text("SELECT * FROM retailer_master WHERE Retailer_ID = :r"),
                       {"r": retailer_id}).mappings().first()
    return dict(row) if row else None


def verify_identity(retailer_id: str, stated_name: str, call_id: int | None = None,
                    engine: Engine | None = None, now: datetime | None = None) -> IdentityResult:
    """Check the name given by the person on the phone against Retailer_Master.

    If ``call_id`` is supplied and verification succeeds, the call is marked verified, which is
    what unlocks purchase history in :func:`get_retailer_context`. Unknown IDs and wrong names
    return the same neutral failure message, so nothing is disclosed.
    """
    engine = engine or default_engine()
    if not isinstance(retailer_id, str) or not isinstance(stated_name, str):
        return IdentityResult(False, "UNKNOWN_RETAILER", str(retailer_id), "Could not verify identity.")
    if not stated_name.strip():
        return IdentityResult(False, "EMPTY_NAME", retailer_id, "No name was provided.")
    with write_transaction(engine) as conn:
        retailer = _fetch_retailer(conn, retailer_id)
        if retailer is None:
            return IdentityResult(False, "UNKNOWN_RETAILER", retailer_id, "Could not verify identity.")
        if not names_match(stated_name, retailer["Retailer_Name"]):
            return IdentityResult(False, "NAME_MISMATCH", retailer_id, "Could not verify identity.")
        if call_id is not None:
            updated = conn.execute(text(
                "UPDATE calls SET identity_verified = 1, identity_verified_at = :t "
                "WHERE call_id = :c AND retailer_id = :r AND ended_at IS NULL"),
                {"t": fmt_ts(now or utc_now()), "c": call_id, "r": retailer_id}).rowcount
            if updated != 1:
                return IdentityResult(False, "CALL_MISMATCH", retailer_id,
                                      "Call is unknown, closed, or belongs to another retailer.")
    return IdentityResult(True, "VERIFIED", retailer_id, "Identity verified.")


def get_retailer_context(retailer_id: str, call_id: int | None = None,
                         engine: Engine | None = None) -> RetailerContext:
    """Return the retailer context, gated by identity verification.

    Purchase history, preferences and profile are included ONLY when ``call_id`` refers to an open
    call for this retailer whose identity has been verified. Unknown retailer IDs return
    ``found=False`` with nothing else.
    """
    with connection_scope(engine, None) as conn:
        retailer = _fetch_retailer(conn, retailer_id) if isinstance(retailer_id, str) else None
        if retailer is None:
            return RetailerContext(found=False, retailer_id=str(retailer_id))
        dnc = is_do_not_call(conn, retailer_id)
        verified = False
        if call_id is not None:
            verified = bool(conn.execute(text(
                "SELECT identity_verified FROM calls WHERE call_id = :c AND retailer_id = :r "
                "AND ended_at IS NULL"), {"c": call_id, "r": retailer_id}).scalar())
        base = dict(found=True, retailer_id=retailer_id, retailer_name=retailer["Retailer_Name"],
                    preferred_language=retailer["Preferred_Language"], do_not_call=dnc,
                    identity_verified=verified)
        if not verified:
            return RetailerContext(**base)
        prefs = conn.execute(text("SELECT * FROM retailer_preferences WHERE Retailer_ID = :r"),
                             {"r": retailer_id}).mappings().first()
        history = conn.execute(text(
            "SELECT h.*, p.Product_Name, p.Pack_Size FROM purchase_history h "
            "JOIN product_master p ON p.SKU_ID = h.SKU_ID WHERE h.Retailer_ID = :r "
            "ORDER BY h.Order_Date DESC, h.Transaction_ID"), {"r": retailer_id}).mappings().all()
        return RetailerContext(**base, profile=retailer, distributor_id=retailer["Distributor_ID"],
                               preferences=dict(prefs) if prefs else None,
                               purchase_history=[dict(h) for h in history])
