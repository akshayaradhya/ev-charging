"""Versioned event contracts shared by producers and the activity consumer."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class SessionEvent(BaseModel):
    """A committed session lifecycle fact, independent of delivery attempts."""

    event_id: UUID
    event_type: Literal["session.started", "session.completed"]
    version: Literal[1] = 1
    source: Literal["session-service"] = "session-service"
    session_id: UUID
    transaction_id: int = Field(gt=0)
    station_id: UUID
    connector_id: int = Field(gt=0)
    occurred_at: datetime
    operation_id: UUID | None = None
    energy_wh: int | None = Field(default=None, ge=0)
