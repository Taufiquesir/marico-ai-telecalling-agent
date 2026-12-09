"""SQLAlchemy engine factory and small query helpers for the SQLite database."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, event, text

from config.settings import DATABASE_URL, DNC_YES


def get_engine(url: str = DATABASE_URL) -> Engine:
    """Create an engine with foreign keys enforced and real transactional DDL.

    The stdlib sqlite3 driver silently auto-commits before DDL, which would break
    all-or-nothing imports. Following the SQLAlchemy documentation, we take over
    transaction control: the driver does not emit BEGIN itself, SQLAlchemy does.
    """
    if url.startswith("sqlite:///") and not url.endswith(":memory:"):
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record) -> None:  # noqa: ANN001
        dbapi_conn.isolation_level = None  # we emit BEGIN ourselves
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys = ON")
        cur.execute("PRAGMA busy_timeout = 10000")  # writers wait for the lock instead of failing
        cur.close()

    @event.listens_for(engine, "begin")
    def _on_begin(conn) -> None:  # noqa: ANN001
        # Write transactions take the write lock up front (BEGIN IMMEDIATE) so that
        # "read available stock, then reserve it" cannot interleave with another writer.
        immediate = conn.get_execution_options().get("sqlite_immediate", False)
        conn.exec_driver_sql("BEGIN IMMEDIATE" if immediate else "BEGIN")

    return engine


_DEFAULT_ENGINES: dict[str, Engine] = {}


def default_engine(url: str = DATABASE_URL) -> Engine:
    """Process-wide cached engine (creates the Phase 1 tables if missing)."""
    if url not in _DEFAULT_ENGINES:
        from engine.ops_schema import ensure_schema  # local import avoids a cycle
        eng = get_engine(url)
        ensure_schema(eng)
        _DEFAULT_ENGINES[url] = eng
    return _DEFAULT_ENGINES[url]


@contextmanager
def write_transaction(engine: Engine) -> Iterator[Connection]:
    """Atomic, write-locked transaction: commits on success, rolls back on any exception."""
    with engine.connect() as conn:
        conn = conn.execution_options(sqlite_immediate=True)
        with conn.begin():
            yield conn


@contextmanager
def connection_scope(engine: Engine | None, conn: Connection | None) -> Iterator[Connection]:
    """Reuse the caller's connection (so work joins its transaction) or open a read connection."""
    if conn is not None:
        yield conn
        return
    with (engine or default_engine()).connect() as c:
        yield c


def get_dnc_retailers(engine: Engine) -> list[str]:
    """Return IDs of retailers flagged Do_Not_Call_Flag = 'Yes' (parameterized)."""
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT Retailer_ID FROM retailer_preferences "
                 "WHERE Do_Not_Call_Flag = :flag ORDER BY Retailer_ID"),
            {"flag": DNC_YES},
        )
        return [r[0] for r in rows]
