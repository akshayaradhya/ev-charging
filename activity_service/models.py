"""Operator-facing contracts for the session activity projection."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class Activity(BaseModel):
    """A processed session or station observation, ordered by recording time."""

    event_id: UUID
    event_type: Literal[
        "session.started",
        "session.completed",
        "station.connected",
        "station.disconnected",
        "connector.status_reported",
    ]
    source: Literal["session-service", "station-gateway"]
    session_id: UUID | None
    transaction_id: int | None
    station_id: UUID
    connector_id: int | None
    occurred_at: datetime
    recorded_at: datetime
    energy_wh: int | None = Field(description="Consumption in Wh for a completed session.")
    authorization_status: Literal["accepted", "invalid", "not_checked"] | None = Field(
        default=None, description="Tag decision at session start, if available."
    )
    status: str | None = Field(description="Connector status reported by the charger, if present.")
    error_code: str | None = Field(description="Error code reported by the charger, if present.")
    device_timestamp: datetime | None = Field(
        description="Charger-supplied report time, if present."
    )
