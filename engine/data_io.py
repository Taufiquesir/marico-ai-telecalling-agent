"""Workbook reading, structural validation and normalization (the E and T of ETL)."""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from config.settings import (DATE_FORMAT, EXPECTED_SHEETS, README_SHEET, SHEET_SPECS,
                             SheetSpec)


class DataValidationError(Exception):
    """Raised when the workbook cannot be loaded safely; carries every issue found."""

    def __init__(self, issues: list[dict[str, Any]]) -> None:
        self.issues = issues
        preview = "; ".join(
            f"{i.get('sheet')}[{i.get('row', '-')}].{i.get('column', '-')}: {i['problem']}"
            for i in issues[:5])
        super().__init__(f"{len(issues)} validation issue(s): {preview}"
                         + (" ..." if len(issues) > 5 else ""))


@dataclass
class CleanSheet:
    """Normalized rows for one sheet, ready for parameterized insertion."""

    spec: SheetSpec
    rows: list[tuple[Any, ...]]
    trimmed_values: int = 0
    issues: list[dict[str, Any]] = field(default_factory=list)


def file_sha256(path: Path) -> str:
    """SHA-256 of a file, used to show the source workbook was not modified."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_workbook(path: Path) -> dict[str, pd.DataFrame]:
    """Read every sheet untouched (object dtype, no type coercion).

    Fully empty rows are removed (they carry no data); nothing else is dropped.
    The README has no header row, so it is returned with columns ``key``/``value``.

    Raises:
        FileNotFoundError: workbook missing.
        DataValidationError: expected sheets missing.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Workbook not found: {path}")
    try:
        raw = pd.read_excel(path, sheet_name=None, dtype=object, header=None,
                            keep_default_na=False, na_values=[""])
    except Exception as exc:  # corrupt / not an xlsx
        raise DataValidationError([{"sheet": "-", "problem": f"cannot read workbook: {exc}"}]) from exc

    missing = [s for s in EXPECTED_SHEETS if s not in raw]
    if missing:
        raise DataValidationError(
            [{"sheet": s, "problem": "expected sheet is missing"} for s in missing])

    frames: dict[str, pd.DataFrame] = {}
    for name in EXPECTED_SHEETS:
        df = raw[name].dropna(how="all").reset_index(drop=True)
        if name == README_SHEET:
            df = df.iloc[:, :2].copy()
            df.columns = ["key", "value"]
        elif df.empty:
            raise DataValidationError([{"sheet": name, "problem": "sheet is empty"}])
        else:
            header = [str(h).strip() if not _is_missing(h) else "" for h in df.iloc[0]]
            df = df.iloc[1:].reset_index(drop=True)
            df.columns = header
            df.attrs["first_excel_row"] = 2
        frames[name] = df
    return frames


def validate_columns(frames: dict[str, pd.DataFrame]) -> list[dict[str, Any]]:
    """Return an issue for every missing or unexpected column (exact match required)."""
    issues: list[dict[str, Any]] = []
    for name, spec in SHEET_SPECS.items():
        cols = list(frames[name].columns)
        for c in spec.columns:
            if c not in cols:
                issues.append({"sheet": name, "column": c, "problem": "expected column missing"})
        for c in cols:
            if c not in spec.columns:
                issues.append({"sheet": name, "column": c, "problem": "unexpected column"})
        dup = {c for c in cols if cols.count(c) > 1}
        for c in dup:
            issues.append({"sheet": name, "column": c, "problem": "duplicate column name"})
    return issues


def _is_missing(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and math.isnan(v):
        return True
    try:
        return bool(pd.isna(v))
    except (TypeError, ValueError):
        return False


def _to_text(v: Any) -> str | None:
    if _is_missing(v):
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    return s or None


def _to_number(v: Any, kind: str) -> tuple[Any, str | None]:
    """Convert to int/float; returns (value, problem)."""
    if _is_missing(v):
        return None, None
    if isinstance(v, bool):
        return None, "boolean is not numeric"
    if isinstance(v, str):
        try:
            num = float(v.strip().replace(",", ""))
        except ValueError:
            return None, f"non-numeric value {v!r}"
    elif isinstance(v, (int, float)) or hasattr(v, "__float__"):
        num = float(v)
    else:
        return None, f"non-numeric value {v!r}"
    if math.isnan(num) or math.isinf(num):
        return None, f"non-finite value {v!r}"
    if kind == "int":
        if not num.is_integer():
            return None, f"non-integer value {v!r} in integer column"
        return int(num), None
    return num, None


def _to_iso_date(v: Any) -> tuple[str | None, str | None]:
    """Normalize to ISO ``YYYY-MM-DD``; strict for strings."""
    if _is_missing(v):
        return None, None
    if isinstance(v, (datetime, pd.Timestamp)):
        return v.date().isoformat(), None
    if isinstance(v, date):
        return v.isoformat(), None
    if isinstance(v, str):
        try:
            return datetime.strptime(v.strip(), DATE_FORMAT).date().isoformat(), None
        except ValueError:
            return None, f"invalid date {v!r} (expected {DATE_FORMAT})"
    return None, f"unsupported date value {v!r}"


def normalize_sheet(df: pd.DataFrame, spec: SheetSpec) -> CleanSheet:
    """Convert one raw sheet to typed tuples, collecting (never swallowing) issues.

    * text/id: whitespace trimmed, blanks -> NULL, IDs always ``str``.
    * int/float: must parse as numbers (ints must be whole).
    * date: normalized to ISO ``YYYY-MM-DD`` text.
    * primary-key columns may not be NULL and may not repeat.
    Rows with problems are reported, not dropped; the caller decides to abort.
    """
    clean = CleanSheet(spec=spec, rows=[])
    columns = list(spec.columns)
    for pos, (_, rec) in enumerate(df.iterrows()):
        excel_row = pos + 2
        out: list[Any] = []
        for col in columns:
            kind, raw = spec.columns[col], rec[col]
            if kind in ("id", "text"):
                val = _to_text(raw)
                if isinstance(raw, str) and val != raw:
                    clean.trimmed_values += 1
                problem = None
            elif kind in ("int", "float"):
                val, problem = _to_number(raw, kind)
            else:
                val, problem = _to_iso_date(raw)
            if problem:
                clean.issues.append({"sheet": spec.sheet, "row": excel_row,
                                     "column": col, "problem": problem})
            out.append(val)
        clean.rows.append(tuple(out))

    pk_idx = [columns.index(c) for c in spec.primary_key]
    seen: dict[tuple[Any, ...], int] = {}
    for pos, row in enumerate(clean.rows):
        key = tuple(row[i] for i in pk_idx)
        if any(k is None for k in key):
            clean.issues.append({"sheet": spec.sheet, "row": pos + 2,
                                 "column": "+".join(spec.primary_key),
                                 "problem": "primary key is missing"})
        elif key in seen:
            clean.issues.append({"sheet": spec.sheet, "row": pos + 2,
                                 "column": "+".join(spec.primary_key),
                                 "problem": f"duplicate primary key {key} (first at row {seen[key]})"})
        else:
            seen[key] = pos + 2
    return clean
