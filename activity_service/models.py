"""Operator-facing contracts for the session activity projection."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class Activity(BaseModel):
    """A processed session event, ordered by recording time."""

    event_id: UUID
    event_type: Literal["session.started", "session.completed"]
    session_id: UUID
    transaction_id: int
    station_id: UUID
    connector_id: int
    occurred_at: datetime
    recorded_at: datetime
    energy_wh: int | None = Field(description="Consumption in Wh for a completed session.")
