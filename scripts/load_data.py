#!/usr/bin/env python3
"""Load the Marico synthetic workbook into SQLite (idempotent, all-or-nothing).

Run from the project root:  python scripts/load_data.py [--workbook X] [--database-url Y]
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

if __package__ in (None, ""):  # allow `python scripts/load_data.py`
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from config.settings import (DATABASE_URL, LOAD_ORDER, README_TABLE, SHEET_SPECS,
                             WORKBOOK_PATH)
from engine.data_io import (CleanSheet, DataValidationError, file_sha256, normalize_sheet,
                            read_workbook, validate_columns)
from engine.db import get_engine
from engine.db_schema import SCHEMA_STATEMENTS


@dataclass
class IngestionSummary:
    """Outcome of a successful load."""

    workbook: Path
    workbook_sha256: str
    database_url: str
    source_rows: dict[str, int] = field(default_factory=dict)
    loaded_rows: dict[str, int] = field(default_factory=dict)
    trimmed_values: dict[str, int] = field(default_factory=dict)

    def render(self) -> str:
        lines = ["=" * 64, "MARICO DATA INGESTION SUMMARY", "=" * 64,
                 f"Workbook : {self.workbook}", f"SHA-256  : {self.workbook_sha256}",
                 f"Database : {self.database_url}", "",
                 f"{'Table':<26}{'Source rows':>12}{'Loaded rows':>13}{'Trimmed':>9}"]
        for table, n in self.source_rows.items():
            lines.append(f"{table:<26}{n:>12}{self.loaded_rows[table]:>13}"
                         f"{self.trimmed_values.get(table, 0):>9}")
        lines += ["", "Status   : SUCCESS (single transaction committed)",
                  "Note     : business-rule issues are NOT checked here; run "
                  "`python scripts/data_quality.py`."]
        return "\n".join(lines)


def _prepare(workbook: Path) -> tuple[dict[str, CleanSheet], list[tuple[str | None, str | None]]]:
    """Read + validate + normalize everything before touching the database."""
    frames = read_workbook(workbook)
    issues = validate_columns(frames)
    if issues:
        raise DataValidationError(issues)
    cleaned = {name: normalize_sheet(frames[name], spec) for name, spec in SHEET_SPECS.items()}
    issues = [i for c in cleaned.values() for i in c.issues]
    if issues:
        raise DataValidationError(issues)
    readme = frames["README"]
    readme_rows = [(None if a is None or a != a else str(a).strip(),
                    None if b is None or b != b else str(b).strip())
                   for a, b in readme.itertuples(index=False)]
    return cleaned, readme_rows


def load_workbook_to_db(workbook: Path = WORKBOOK_PATH, engine: Engine | None = None,
                        database_url: str = DATABASE_URL) -> IngestionSummary:
    """Load all sheets inside ONE transaction; any failure rolls everything back.

    Re-running replaces the source tables' contents (no duplicates). The
    ``inventory_reservations`` table is never touched. Foreign-key checks are
    deferred to commit so a reload can delete and re-insert parents safely, yet
    a genuinely orphaned row (or an orphaned reservation) still aborts the load.

    Raises:
        DataValidationError: structural / type problems found in the workbook.
        sqlalchemy.exc.SQLAlchemyError: database-level failure (e.g. FK violation).
    """
    workbook = Path(workbook)
    cleaned, readme_rows = _prepare(workbook)
    engine = engine or get_engine(database_url)
    summary = IngestionSummary(workbook, file_sha256(workbook), str(engine.url))

    with engine.begin() as conn:
        conn.exec_driver_sql("PRAGMA defer_foreign_keys = ON")
        for stmt in SCHEMA_STATEMENTS:
            conn.exec_driver_sql(stmt)
        for table in [README_TABLE] + [SHEET_SPECS[s].table for s in reversed(LOAD_ORDER)]:
            conn.exec_driver_sql(f"DELETE FROM {table}")  # table names are config constants

        conn.exec_driver_sql(f"INSERT INTO {README_TABLE} (key, value) VALUES (?, ?)", readme_rows)
        summary.source_rows[README_TABLE] = summary.loaded_rows[README_TABLE] = len(readme_rows)
        for sheet in LOAD_ORDER:
            c = cleaned[sheet]
            cols = list(c.spec.columns)
            sql = (f"INSERT INTO {c.spec.table} ({', '.join(cols)}) "
                   f"VALUES ({', '.join('?' * len(cols))})")
            conn.exec_driver_sql(sql, c.rows)
            summary.source_rows[c.spec.table] = len(c.rows)
            summary.trimmed_values[c.spec.table] = c.trimmed_values

        violations = conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise DataValidationError([
                {"sheet": v[0], "row": v[1], "column": "-",
                 "problem": f"foreign key violation -> {v[2]}"} for v in violations])

        for table in summary.source_rows:
            summary.loaded_rows[table] = conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workbook", type=Path, default=WORKBOOK_PATH)
    parser.add_argument("--database-url", default=DATABASE_URL)
    args = parser.parse_args(argv)
    try:
        summary = load_workbook_to_db(args.workbook, database_url=args.database_url)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except DataValidationError as exc:
        print(f"INGESTION FAILED - nothing was written.\n{len(exc.issues)} issue(s):", file=sys.stderr)
        for i in exc.issues[:50]:
            print(f"  - {i.get('sheet')} row {i.get('row', '-')} col {i.get('column', '-')}: "
                  f"{i['problem']}", file=sys.stderr)
        if len(exc.issues) > 50:
            print(f"  ... and {len(exc.issues) - 50} more", file=sys.stderr)
        return 1
    except SQLAlchemyError as exc:
        print(f"INGESTION FAILED - transaction rolled back.\nDatabase error: {exc}", file=sys.stderr)
        return 1
    print(summary.render())
    return 0


if __name__ == "__main__":
    sys.exit(main())
