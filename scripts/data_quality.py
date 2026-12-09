#!/usr/bin/env python3
"""Read-only data-quality audit of the Marico workbook.

Reports problems; never fixes, drops or alters data. Run from the project root:
    python scripts/data_quality.py
Outputs docs/data_quality_report.md and docs/data_quality_report.json.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd

from config.settings import (ALLOWED_DNC_FLAGS, ALLOWED_STOCK_STATUSES, AS_OF_DATE,
                             AUDIT_JSON_PATH, AUDIT_MARKDOWN_PATH, AUDIT_MAX_EXAMPLES,
                             DATE_FORMAT, DNC_YES, README_RECORDS_KEY, SHEET_SPECS,
                             STOCK_STATUS_OUT, WORKBOOK_PATH)
from engine.data_io import DataValidationError, file_sha256, read_workbook, validate_columns

Frames = dict[str, pd.DataFrame]
Check = dict[str, Any]


# ----------------------------------------------------------------- helpers
def _blank(v: Any) -> bool:
    return v is None or bool(pd.isna(v)) or (isinstance(v, str) and not v.strip())


def _num(series: pd.Series) -> pd.Series:
    """Numeric view of a column; non-numeric -> NaN (detected separately)."""
    return pd.to_numeric(series, errors="coerce")


def _parse_date(v: Any) -> date | None:
    if _blank(v):
        return None
    if isinstance(v, (datetime, pd.Timestamp)):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return datetime.strptime(str(v).strip(), DATE_FORMAT).date()
    except ValueError:
        return None


def _examples(df: pd.DataFrame, cols: list[str] | None = None) -> list[dict[str, Any]]:
    sub = df[cols] if cols else df
    out = sub.head(AUDIT_MAX_EXAMPLES).astype(object).where(sub.head(AUDIT_MAX_EXAMPLES).notna(), None)
    return [{k: (v if isinstance(v, (int, float, str, type(None))) else str(v))
             for k, v in r.items()} for r in out.to_dict("records")]


def _check(cid: str, title: str, severity: str, description: str, count: int,
           examples: list[Any] | None = None, details: dict[str, Any] | None = None,
           informational: bool = False) -> Check:
    """Build a check record. status: pass | fail | info."""
    status = "info" if informational else ("pass" if count == 0 else "fail")
    return {"id": cid, "title": title, "severity": severity if status == "fail" else
            ("info" if status == "info" else "none"), "status": status,
            "description": description, "issue_count": int(count),
            "examples": examples or [], "details": details or {}}


def _excel_row(idx: int) -> int:
    return int(idx) + 2


# ------------------------------------------------------------------ checks
def check_structure(frames: Frames) -> Check:
    issues = validate_columns(frames)
    return _check("DQ01", "Sheet and column structure", "error",
                  "All expected sheets present with exactly the expected columns.",
                  len(issues), issues)


def check_missing(frames: Frames) -> Check:
    rows, total = [], 0
    for name, spec in SHEET_SPECS.items():
        df = frames[name]
        for col in spec.columns:
            if col not in df:
                continue
            n = int(df[col].map(_blank).sum())
            if n:
                total += n
                rows.append({"sheet": name, "column": col, "missing_or_blank": n})
    return _check("DQ02", "Missing / blank values", "error",
                  "Empty or whitespace-only cells in any data column.", total, rows)


def check_duplicate_keys(frames: Frames) -> Check:
    found, total = [], 0
    for name, spec in SHEET_SPECS.items():
        df = frames[name]
        if not all(c in df for c in spec.primary_key):
            continue
        dups = df[df.duplicated(list(spec.primary_key), keep=False)]
        if len(dups):
            total += len(dups)
            for idx, r in dups.head(AUDIT_MAX_EXAMPLES).iterrows():
                found.append({"sheet": name, "row": _excel_row(idx),
                              **{k: r[k] for k in spec.primary_key}})
    return _check("DQ03", "Duplicate primary keys", "error",
                  "Retailer_ID, SKU_ID, Transaction_ID, Scenario_ID, Retailer_ID (preferences) "
                  "and (Distributor_ID, SKU_ID) (inventory) must each be unique.", total, found)


def check_duplicate_combos(frames: Frames) -> list[Check]:
    inv, ph = frames["Distributor_Inventory"], frames["Purchase_History"]
    d_inv = inv[inv.duplicated(["Distributor_ID", "SKU_ID"], keep=False)]
    d_ph = ph[ph.duplicated(["Retailer_ID", "SKU_ID"], keep=False)]
    return [
        _check("DQ04a", "Duplicate distributor-SKU inventory combinations", "error",
               "Distributor_Inventory has no Retailer_ID column; stock is held per "
               "(Distributor_ID, SKU_ID). Each pair should appear once.",
               len(d_inv), _examples(d_inv)),
        _check("DQ04b", "Duplicate retailer-SKU purchase-history combinations", "warning",
               "Purchase_History appears to hold one summary row per retailer-SKU pair "
               "(it carries last/previous/average quantities); repeats would be ambiguous.",
               len(d_ph), _examples(d_ph)),
    ]


def check_orphans(frames: Frames) -> list[Check]:
    ret = set(frames["Retailer_Master"]["Retailer_ID"])
    sku = set(frames["Product_Master"]["SKU_ID"])
    dist_r = set(frames["Retailer_Master"]["Distributor_ID"])
    dist_i = set(frames["Distributor_Inventory"]["Distributor_ID"])
    ph, inv, pref = frames["Purchase_History"], frames["Distributor_Inventory"], frames["Retailer_Preferences"]

    def orphan(df: pd.DataFrame, col: str, valid: set, label: str) -> tuple[int, list]:
        bad = df[~df[col].isin(valid)]
        return len(bad), [{"source": label, "row": _excel_row(i), col: r[col]}
                          for i, r in bad.head(AUDIT_MAX_EXAMPLES).iterrows()]

    n1, e1 = orphan(ph, "Retailer_ID", ret, "Purchase_History")
    n2, e2 = orphan(pref, "Retailer_ID", ret, "Retailer_Preferences")
    n3, e3 = orphan(ph, "SKU_ID", sku, "Purchase_History")
    n4, e4 = orphan(inv, "SKU_ID", sku, "Distributor_Inventory")
    n5, e5 = orphan(frames["Retailer_Master"], "Distributor_ID", dist_i, "Retailer_Master")
    n6, e6 = orphan(inv, "Distributor_ID", dist_r, "Distributor_Inventory")
    no_pref = sorted(ret - set(pref["Retailer_ID"]))
    return [
        _check("DQ05a", "Orphan retailer references", "error",
               "Retailer_IDs in Purchase_History / Retailer_Preferences absent from Retailer_Master.",
               n1 + n2, e1 + e2),
        _check("DQ05b", "Orphan SKU references", "error",
               "SKU_IDs in Purchase_History / Distributor_Inventory absent from Product_Master.",
               n3 + n4, e3 + e4),
        _check("DQ05c", "Distributor_ID value consistency (no distributor master exists)", "warning",
               "Retailer_Master.Distributor_ID values with no inventory rows and vice versa. "
               "Checked by value only; the workbook has no distributor master to reference.",
               n5 + n6, e5 + e6),
        _check("DQ05d", "Retailers without a preferences row", "warning",
               "Every retailer should have a Retailer_Preferences row (needed for DNC checks).",
               len(no_pref), no_pref[:AUDIT_MAX_EXAMPLES]),
    ]


def check_dates(frames: Frames) -> list[Check]:
    bad, future = [], []
    for sheet, col in (("Purchase_History", "Order_Date"), ("Distributor_Inventory", "Last_Updated")):
        for idx, v in frames[sheet][col].items():
            if _blank(v):
                continue
            d = _parse_date(v)
            if d is None:
                bad.append({"sheet": sheet, "row": _excel_row(idx), "column": col, "value": str(v)})
            elif d > AS_OF_DATE:
                future.append({"sheet": sheet, "row": _excel_row(idx), "column": col, "value": d.isoformat()})
    ph = frames["Purchase_History"]
    mism = []
    for idx, r in ph.iterrows():
        d, days = _parse_date(r["Order_Date"]), _num(pd.Series([r["Days_Since_Last_Order"]])).iloc[0]
        if d is not None and pd.notna(days) and (AS_OF_DATE - d).days != int(days):
            mism.append({"row": _excel_row(idx), "Transaction_ID": r["Transaction_ID"],
                         "Order_Date": d.isoformat(), "Days_Since_Last_Order": int(days),
                         "expected_from_AS_OF_DATE": (AS_OF_DATE - d).days})
    return [
        _check("DQ06a", "Invalid dates", "error",
               f"Unparseable dates (strict {DATE_FORMAT}) in Order_Date / Last_Updated.",
               len(bad), bad),
        _check("DQ06b", "Dates after AS_OF_DATE", "error",
               f"Dates later than AS_OF_DATE ({AS_OF_DATE}).", len(future), future),
        _check("DQ06c", "Days_Since_Last_Order inconsistent with Order_Date", "warning",
               f"Days_Since_Last_Order should equal AS_OF_DATE ({AS_OF_DATE}) - Order_Date.",
               len(mism), mism[:AUDIT_MAX_EXAMPLES], {"total_mismatches": len(mism)}),
    ]


NUMERIC_COLS: dict[str, list[str]] = {
    "Retailer_Master": ["Estimated_Monthly_Sales_INR"],
    "Product_Master": ["MRP_INR", "Distributor_Billing_Price_INR", "MOQ_Units"],
    "Purchase_History": ["Last_Order_Quantity_Units", "Previous_Order_Quantity_Units",
                         "Average_Monthly_Quantity_Units", "Days_Since_Last_Order"],
    "Distributor_Inventory": ["Available_Stock_Units"],
    "Retailer_Preferences": ["Purchase_Frequency_Days", "Typical_Order_Value_INR"],
}


def check_numeric(frames: Frames) -> list[Check]:
    nonnum, neg, nonint = [], [], []
    for sheet, cols in NUMERIC_COLS.items():
        for col in cols:
            raw = frames[sheet][col]
            nums = _num(raw)
            for idx in raw.index[nums.isna() & ~raw.map(_blank)]:
                nonnum.append({"sheet": sheet, "row": _excel_row(idx), "column": col, "value": str(raw[idx])})
            for idx in nums.index[nums < 0]:
                neg.append({"sheet": sheet, "row": _excel_row(idx), "column": col, "value": float(nums[idx])})
            if SHEET_SPECS[sheet].columns[col] == "int":
                for idx in nums.index[nums.notna() & (nums % 1 != 0)]:
                    nonint.append({"sheet": sheet, "row": _excel_row(idx), "column": col, "value": float(nums[idx])})
    pm = frames["Product_Master"]
    price, mrp = _num(pm["Distributor_Billing_Price_INR"]), _num(pm["MRP_INR"])
    zero = pm[(price <= 0) | (mrp <= 0)]
    inverted = pm[price > mrp]
    return [
        _check("DQ07a", "Non-numeric values in numeric columns", "error",
               "Text where a number is required.", len(nonnum), nonnum[:AUDIT_MAX_EXAMPLES]),
        _check("DQ07b", "Negative quantities / prices / values", "error",
               "Any negative number in a quantity, price, sales or day-count column.",
               len(neg), neg[:AUDIT_MAX_EXAMPLES]),
        _check("DQ07c", "Fractional values in integer columns", "error",
               "Unit quantities and day counts must be whole numbers.", len(nonint),
               nonint[:AUDIT_MAX_EXAMPLES]),
        _check("DQ07d", "Zero prices or billing price above MRP", "error",
               "Price sanity: prices must be positive and billing price must not exceed MRP.",
               len(zero) + len(inverted), _examples(pd.concat([zero, inverted]).drop_duplicates())),
    ]


def check_dnc(frames: Frames) -> list[Check]:
    pref = frames["Retailer_Preferences"]
    bad = pref[~pref["Do_Not_Call_Flag"].isin(ALLOWED_DNC_FLAGS)]
    dnc = pref[pref["Do_Not_Call_Flag"] == DNC_YES]
    ph = frames["Purchase_History"]
    return [
        _check("DQ08a", "Invalid Do_Not_Call_Flag values", "error",
               f"Only {sorted(ALLOWED_DNC_FLAGS)} are valid (exact, case-sensitive).",
               len(bad), _examples(bad, ["Retailer_ID", "Do_Not_Call_Flag"])),
        _check("DQ08b", "Do-Not-Call retailers (informational)", "info",
               "Retailers the agent must NEVER call. Listed so downstream logic can be verified.",
               len(dnc), list(dnc["Retailer_ID"]),
               {"with_purchase_history": int(dnc["Retailer_ID"].isin(ph["Retailer_ID"]).sum())},
               informational=True),
    ]


def check_stock_status(frames: Frames) -> list[Check]:
    inv = frames["Distributor_Inventory"].copy()
    inv["qty"] = _num(inv["Available_Stock_Units"])
    bad_status = inv[~inv["Stock_Status"].isin(ALLOWED_STOCK_STATUSES)]
    out_pos = inv[(inv["Stock_Status"] == STOCK_STATUS_OUT) & (inv["qty"] > 0)]
    zero_not_out = inv[(inv["qty"] == 0) & (inv["Stock_Status"] != STOCK_STATUS_OUT)]
    ranges = {s: {"rows": int(len(g)), "min_units": g["qty"].min(), "max_units": g["qty"].max()}
              for s, g in inv.groupby("Stock_Status")}
    ranges = {s: {k: (None if pd.isna(v) else int(v)) for k, v in d.items()} for s, d in ranges.items()}
    low, avail = inv[inv["Stock_Status"] == "Low stock"]["qty"], inv[inv["Stock_Status"] == "Available"]["qty"]
    overlap = bool(len(low) and len(avail) and low.max() >= avail.min())
    return [
        _check("DQ09a", "Unknown stock status labels", "error",
               f"Allowed: {sorted(ALLOWED_STOCK_STATUSES)}.", len(bad_status),
               _examples(bad_status, ["Distributor_ID", "SKU_ID", "Stock_Status"])),
        _check("DQ09b", "Stock status contradicts quantity", "error",
               "'Out of stock' with units > 0, or 0 units with a status other than 'Out of stock'.",
               len(out_pos) + len(zero_not_out),
               _examples(pd.concat([out_pos, zero_not_out]), ["Distributor_ID", "SKU_ID",
                                                              "Available_Stock_Units", "Stock_Status"])),
        _check("DQ09c", "Available vs Low-stock thresholds overlap", "warning",
               "The workbook states no threshold between 'Low stock' and 'Available'. If observed unit "
               "ranges overlap, the label is not a pure function of quantity (maybe it is relative to "
               "SKU velocity). The agent should rely on Available_Stock_Units, not the label.",
               1 if overlap else 0, details={"observed_ranges": ranges}),
    ]


def check_record_counts(frames: Frames) -> list[Check]:
    readme = frames["README"]
    claim = next((str(v) for k, v in readme.itertuples(index=False) if str(k).strip() == README_RECORDS_KEY), "")
    num = lambda s: int(s.replace(",", ""))  # noqa: E731
    pats = {"Retailer_Master": r"([\d,]+) retailers", "Product_Master": r"([\d,]+) SKUs",
            "Purchase_History": r"([\d,]+) purchase-history rows",
            "Distributor_Inventory": r"([\d,]+) distributor-SKU inventory rows",
            "Retailer_Preferences": r"([\d,]+) preference rows", "Call_Scenarios": r"([\d,]+) test scenarios"}
    rows, mism = [], []
    for sheet, pat in pats.items():
        m = re.search(pat, claim)
        actual = len(frames[sheet])
        claimed = num(m.group(1)) if m else None
        rec = {"sheet": sheet, "readme_claims": claimed, "actual_rows": actual}
        rows.append(rec)
        if claimed != actual:
            mism.append(rec)
    scen = len(frames["Call_Scenarios"])
    return [_check("DQ10", "Actual row counts vs README claims", "warning",
                   f"README '{README_RECORDS_KEY}' text: \"{claim}\". Actual call scenarios: {scen}. "
                   "Use ACTUAL counts, not the README text.", len(mism), mism,
                   {"all_counts": rows, "actual_call_scenarios": scen})]


def check_scenario_text(frames: Frames) -> Check:
    sc, bad = frames["Call_Scenarios"], []
    for idx, r in sc.iterrows():
        for col in ("Expected_Agent_Behaviour", "Pass_Criteria"):
            v = r[col]
            if not _blank(v) and str(v).strip().endswith((";", ",", ":")):
                bad.append({"Scenario_ID": r["Scenario_ID"], "column": col, "value": str(v)})
    return _check("DQ11", "Possibly truncated scenario text", "warning",
                  "Expected behaviour / pass criteria ending in ';' ',' ':' look cut off. "
                  "Do not guess the missing rule; confirm with the challenge owner.", len(bad), bad)


def check_history_vs_inventory(frames: Frames) -> list[Check]:
    ph = frames["Purchase_History"].copy()
    ret = frames["Retailer_Master"][["Retailer_ID", "Distributor_ID"]]
    inv = frames["Distributor_Inventory"][["Distributor_ID", "SKU_ID", "Available_Stock_Units", "Stock_Status"]]
    m = ph.merge(ret, on="Retailer_ID", how="left").merge(inv, on=["Distributor_ID", "SKU_ID"], how="left")
    m["last_q"], m["stock"] = _num(m["Last_Order_Quantity_Units"]), _num(m["Available_Stock_Units"])
    m["avg_q"] = _num(m["Average_Monthly_Quantity_Units"])
    cols = ["Transaction_ID", "Retailer_ID", "Distributor_ID", "SKU_ID", "Last_Order_Quantity_Units",
            "Available_Stock_Units", "Stock_Status"]
    no_inv = m[m["Stock_Status"].isna()]
    exceed = m[m["stock"].notna() & (m["last_q"] > m["stock"])]
    out = m[m["Stock_Status"] == STOCK_STATUS_OUT]
    return [
        _check("DQ12a", "Purchased SKU has no inventory row at the retailer's distributor", "warning",
               "Retailer -> Distributor_ID -> (Distributor_ID, SKU_ID) lookup finds nothing.",
               len(no_inv), _examples(no_inv, cols), {"purchase_rows": len(m)}),
        _check("DQ12b", "Last order quantity exceeds current available stock", "warning",
               "Repeating the last order would breach 'never exceed available stock'. "
               "Recommendations must be capped by stock.", len(exceed), _examples(exceed, cols),
               {"purchase_rows": len(m), "share_pct": round(100 * len(exceed) / max(len(m), 1), 2)}),
        _check("DQ12c", "Previously purchased SKU currently out of stock", "info",
               "Retailer-SKU pairs with history whose distributor shows zero/Out-of-stock stock.",
               len(out), _examples(out, cols), {"purchase_rows": len(m)}, informational=True),
    ]


def check_language_consistency(frames: Frames) -> Check:
    m = frames["Retailer_Master"][["Retailer_ID", "Preferred_Language"]].merge(
        frames["Retailer_Preferences"][["Retailer_ID", "Preferred_Language"]],
        on="Retailer_ID", suffixes=("_master", "_prefs"))
    bad = m[m["Preferred_Language_master"] != m["Preferred_Language_prefs"]]
    return _check("DQ13", "Preferred_Language differs between Retailer_Master and Retailer_Preferences",
                  "warning", "The same attribute is stored twice; it should agree.", len(bad), _examples(bad))


# ------------------------------------------------------------------ driver
def run_audit(frames: Frames, workbook: Path | None = None) -> dict[str, Any]:
    """Run every check on in-memory frames and return the JSON-serializable report."""
    structure = check_structure(frames)
    checks: list[Check] = [structure]
    if structure["status"] == "pass":
        checks += [check_missing(frames), check_duplicate_keys(frames), *check_duplicate_combos(frames),
                   *check_orphans(frames), *check_dates(frames), *check_numeric(frames),
                   *check_dnc(frames), *check_stock_status(frames), *check_record_counts(frames),
                   check_scenario_text(frames), *check_history_vs_inventory(frames),
                   check_language_consistency(frames)]
    fails = [c for c in checks if c["status"] == "fail"]
    return {
        "generated_for_as_of_date": AS_OF_DATE.isoformat(),
        "workbook": str(workbook) if workbook else None,
        "workbook_sha256": file_sha256(workbook) if workbook else None,
        "sheet_row_counts": {k: len(v) for k, v in frames.items()},
        "summary": {"checks_run": len(checks),
                    "passed": sum(c["status"] == "pass" for c in checks),
                    "failed_errors": sum(c["severity"] == "error" for c in fails),
                    "failed_warnings": sum(c["severity"] == "warning" for c in fails),
                    "informational": sum(c["status"] == "info" for c in checks)},
        "interpretation": {
            "scope": "Every check audits SOURCE DATA. None of them measures pipeline health.",
            "error": "Source data violates a rule the loader/DB relies on; ingestion would fail or be unsafe.",
            "warning": "Source-data finding, reported not fixed. Ingestion still succeeds; "
                       "downstream logic must handle it.",
            "info": "Context only.",
            "pipeline_errors_found": sum(c["severity"] == "error" for c in fails),
        },
        "checks": checks,
    }


def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    L = ["# Data Quality Report", "",
         f"- As-of date: `{report['generated_for_as_of_date']}`",
         f"- Workbook: `{Path(report['workbook']).name if report['workbook'] else 'n/a'}`"
         f" (SHA-256 `{(report['workbook_sha256'] or 'n/a')[:16]}...`)",
         "- Policy: this audit **reports** problems; it never fixes or drops data.", "",
         "## How to read this report", "",
         "Every check audits the **source data**, not the pipeline. Ingestion health is shown by the "
         "loader summary (and its exit code), not here.",
         "",
         "| Level | Meaning |", "|---|---|",
         "| ERROR | Source data breaks a rule the loader/DB depends on (pipeline would fail or be unsafe). |",
         "| WARNING | **Known source-data finding**, reported and left unchanged. Ingestion still succeeds. |",
         "| INFO | Context only. |", "",
         f"**Pipeline-blocking errors: {report['summary']['failed_errors']}.** "
         f"Source-data warnings: {report['summary']['failed_warnings']} "
         "(README count mismatches, truncated scenario text, last-order vs stock). "
         "These are real issues in the supplied workbook and are intentionally visible, not suppressed.", "",
         "## Summary", "",
         f"Checks run: **{s['checks_run']}** | passed: **{s['passed']}** | "
         f"errors: **{s['failed_errors']}** | warnings: **{s['failed_warnings']}** | "
         f"info: **{s['informational']}**", "",
         "| Sheet | Rows |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in report["sheet_row_counts"].items()]
    L += ["", "## Results", "", "| ID | Check | Result | Count |", "|---|---|---|---|"]
    tag = {"pass": "PASS", "info": "INFO"}
    for c in report["checks"]:
        res = tag.get(c["status"], c["severity"].upper())
        L.append(f"| {c['id']} | {c['title']} | {res} | {c['issue_count']} |")
    L += ["", "## Details", ""]
    for c in report["checks"]:
        if c["status"] == "pass":
            continue
        L += [f"### {c['id']} - {c['title']} ({c['status'].upper()}, {c['severity']})", "",
              c["description"], "", f"Count: **{c['issue_count']}**", ""]
        if c["details"]:
            L += ["```json", json.dumps(c["details"], indent=2, default=str), "```", ""]
        if c["examples"]:
            L += [f"Examples (up to {AUDIT_MAX_EXAMPLES}):", "```json",
                  json.dumps(c["examples"], indent=2, default=str), "```", ""]
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--workbook", type=Path, default=WORKBOOK_PATH)
    p.add_argument("--markdown", type=Path, default=AUDIT_MARKDOWN_PATH)
    p.add_argument("--json", type=Path, default=AUDIT_JSON_PATH)
    args = p.parse_args(argv)
    try:
        frames = read_workbook(args.workbook)
    except (FileNotFoundError, DataValidationError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    report = run_audit(frames, args.workbook)
    args.markdown.parent.mkdir(parents=True, exist_ok=True)
    args.markdown.write_text(render_markdown(report), encoding="utf-8")
    args.json.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    s = report["summary"]
    print(f"Audit complete: {s['checks_run']} checks | {s['failed_errors']} errors | "
          f"{s['failed_warnings']} warnings | {s['informational']} info")
    for c in report["checks"]:
        print(f"  [{c['status'].upper():4}] {c['id']:6} {c['title']} ({c['issue_count']})")
    print(f"Wrote {args.markdown} and {args.json}")
    return 1 if s["failed_errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
