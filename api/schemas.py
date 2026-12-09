"""Request validation models."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CALL_ID_PATTERN = r"^[0-9a-f]{32}$"


class StartCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    retailer_id: str = Field(pattern=r"^R\d{3,6}$")
    mode: Literal["voice", "text"] = "text"


class EndCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    call_id: str = Field(pattern=CALL_ID_PATTERN)
    outcome: Literal["NO_ORDER", "OTHER"] = "OTHER"
    reason: str = Field(default="ended_by_operator", max_length=60, pattern=r"^[a-z_]+$")
