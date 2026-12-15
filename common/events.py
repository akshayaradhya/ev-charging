"""Versioned event contracts shared by producers and the activity consumer."""

from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, TypeAdapter, model_validator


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
    authorization_status: Literal["accepted", "invalid", "not_checked"] | None = None


class StationEvent(BaseModel):
    """A committed gateway observation, distinct from session state."""

    event_id: UUID
    event_type: Literal["station.connected", "station.disconnected", "connector.status_reported"]
    version: Literal[1] = 1
    source: Literal["station-gateway"] = "station-gateway"
    station_id: UUID
    occurred_at: datetime
    connector_id: int | None = Field(default=None, gt=0)
    status: str | None = None
    error_code: str | None = None
    device_timestamp: datetime | None = None

    @model_validator(mode="after")
    def validate_observation(self) -> Self:
        """Require report details for status events and exclude them for connections."""
        if self.event_type == "connector.status_reported":
            if self.connector_id is None or not self.status or not self.error_code:
                raise ValueError("connector status events require connector, status and error code")
        elif any(
            value is not None
            for value in (self.connector_id, self.status, self.error_code, self.device_timestamp)
        ):
            raise ValueError("connection events cannot contain connector report fields")
        return self


ActivityEvent = SessionEvent | StationEvent
EVENT_ADAPTER: TypeAdapter[ActivityEvent] = TypeAdapter(ActivityEvent)
