"""Internal session-service request and response contracts."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from common.limits import OCPP_ID_TAG_MAX_LENGTH, POSTGRES_INTEGER_MAX


class StartSession(BaseModel):
    """Trusted gateway request to record a simulated charging start."""

    station_id: UUID
    connector_id: int = Field(gt=0, le=POSTGRES_INTEGER_MAX)
    started_at: datetime
    meter_start_wh: int = Field(ge=0, le=POSTGRES_INTEGER_MAX)
    id_tag: str = Field(
        min_length=1,
        max_length=OCPP_ID_TAG_MAX_LENGTH,
        description="Simulated charging credential.",
    )

    @field_validator("started_at")
    @classmethod
    def timezone_required(cls, value: datetime) -> datetime:
        """Require an unambiguous device observation time."""
        if value.utcoffset() is None:
            raise ValueError("timestamp must include a timezone")
        return value


class ChargingTag(BaseModel):
    """Local charging permission for an OCPP identifier."""

    id_tag: str = Field(
        min_length=1,
        max_length=OCPP_ID_TAG_MAX_LENGTH,
        description="Simulated charging identifier.",
    )
    active: bool = Field(description="Whether this identifier may start new sessions.")
    expected_version: int = Field(ge=0, description="Last observed version, or zero to create.")


class ChargingTagView(BaseModel):
    """Current local permission and its revision."""

    id_tag: str
    active: bool
    version: int


class MeterReading(BaseModel):
    """One cumulative imported-energy reading in whole watt-hours."""

    observed_at: datetime
    energy_wh: int = Field(ge=0, le=POSTGRES_INTEGER_MAX)

    @field_validator("observed_at")
    @classmethod
    def timezone_required(cls, value: datetime) -> datetime:
        """Require an unambiguous device observation time."""
        if value.utcoffset() is None:
            raise ValueError("timestamp must include a timezone")
        return value


class MeterUpdate(BaseModel):
    """An atomic batch of ordered readings for one active connector transaction."""

    station_id: UUID
    connector_id: int = Field(gt=0)
    readings: list[MeterReading] = Field(min_length=1, max_length=100)


class StopSession(BaseModel):
    """Final cumulative reading and device time for an active transaction."""

    station_id: UUID
    stopped_at: datetime
    meter_stop_wh: int = Field(ge=0, le=POSTGRES_INTEGER_MAX)

    @field_validator("stopped_at")
    @classmethod
    def timezone_required(cls, value: datetime) -> datetime:
        """Require an unambiguous device observation time."""
        if value.utcoffset() is None:
            raise ValueError("timestamp must include a timezone")
        return value


class ReadingView(BaseModel):
    """An accepted meter reading with device and service timestamps."""

    observed_at: datetime
    received_at: datetime
    energy_wh: int


class SessionView(BaseModel):
    """Authoritative session details; energy is available after completion."""

    id: UUID
    transaction_id: int
    station_id: UUID
    connector_id: int
    state: Literal["active", "completed"]
    authorization_status: Literal["accepted", "invalid", "not_checked"] = "not_checked"
    started_at: datetime
    meter_start_wh: int
    stopped_at: datetime | None
    meter_stop_wh: int | None
    energy_wh: int | None
    readings: list[ReadingView]
