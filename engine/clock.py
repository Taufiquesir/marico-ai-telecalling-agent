"""Time helpers. All stored timestamps are naive UTC ISO strings (``YYYY-MM-DDTHH:MM:SS``)."""
from __future__ import annotations

from datetime import datetime, timezone

TS_FORMAT = "%Y-%m-%dT%H:%M:%S"


def utc_now() -> datetime:
    """Current UTC time as a naive datetime (seconds precision)."""
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def fmt_ts(dt: datetime) -> str:
    """Format a datetime exactly as stored in the database."""
    return dt.strftime(TS_FORMAT)


def parse_ts(value: str) -> datetime:
    """Parse a stored timestamp."""
    return datetime.strptime(value, TS_FORMAT)
