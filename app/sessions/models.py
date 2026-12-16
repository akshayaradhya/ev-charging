"""Operator-facing contracts for authoritative session history."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from common.limits import OCPP_ID_TAG_MAX_LENGTH


class ChargingTag(BaseModel):
    """Local permission to start charging with an OCPP identifier."""

    id_tag: str = Field(
        min_length=1,
        max_length=OCPP_ID_TAG_MAX_LENGTH,
        description="Simulated charging identifier.",
    )
    active: bool = Field(description="Whether this identifier may start new sessions.")
    expected_version: int = Field(ge=0, description="Last observed version, or zero to create.")


class ChargingTagView(BaseModel):
    """Current permission and its revision."""

    id_tag: str
    active: bool
    version: int


class ReadingObservation(BaseModel):
    """An accepted cumulative meter reading and its observation times."""

    observed_at: datetime = Field(description="Device-reported reading time.")
    received_at: datetime = Field(description="Time the session service received the reading.")
    energy_wh: int = Field(strict=True, description="Cumulative energy register in Wh.")


class SessionObservation(BaseModel):
    """An authoritative session returned by the session service."""

    id: UUID = Field(description="Platform session identifier.")
    transaction_id: int = Field(strict=True, gt=0, description="OCPP transaction identifier.")
    station_id: UUID = Field(description="Platform station identifier.")
    connector_id: int = Field(strict=True, gt=0, description="Physical connector number.")
    state: Literal["active", "completed"] = Field(description="Authoritative session state.")
    authorization_status: Literal["accepted", "invalid", "not_checked"] = Field(
        description="Tag decision at reported start; not_checked denotes a historical session."
    )
    started_at: datetime = Field(description="Device-reported session start time.")
    meter_start_wh: int = Field(
        strict=True, description="Starting cumulative energy register in Wh."
    )
    stopped_at: datetime | None = Field(description="Device-reported stop time, if completed.")
    meter_stop_wh: int | None = Field(
        strict=True, description="Final cumulative register in Wh, if completed."
    )
    energy_wh: int | None = Field(strict=True, description="Consumed energy in Wh, if completed.")
    readings: list[ReadingObservation] = Field(description="Accepted cumulative meter readings.")
