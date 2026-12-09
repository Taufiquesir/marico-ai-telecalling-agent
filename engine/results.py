"""Common structured result type for state-changing operations."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Result:
    """Outcome of an operation. Business failures are returned, never raised.

    ``code`` is a stable machine-readable string (e.g. ``INSUFFICIENT_STOCK``);
    ``message`` is for humans; ``data`` carries the structured record.
    """

    ok: bool
    code: str
    message: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
