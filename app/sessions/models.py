"""Operator-facing contracts for authoritative session history."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ReadingObservation(BaseModel):
    """An accepted cumulative meter reading and its observation times."""

    observed_at: datetime = Field(description="Device-reported reading time.")
    received_at: datetime = Field(description="Time the session service received the reading.")
    energy_wh: int = Field(description="Cumulative energy register in Wh.")


class SessionObservation(BaseModel):
    """An authoritative session returned by the session service."""

    id: UUID = Field(description="Platform session identifier.")
    transaction_id: int = Field(description="OCPP transaction identifier.")
    station_id: UUID = Field(description="Platform station identifier.")
    connector_id: int = Field(description="Physical connector number.")
    state: Literal["active", "completed"] = Field(description="Authoritative session state.")
    started_at: datetime = Field(description="Device-reported session start time.")
    meter_start_wh: int = Field(description="Starting cumulative energy register in Wh.")
    stopped_at: datetime | None = Field(description="Device-reported stop time, if completed.")
    meter_stop_wh: int | None = Field(description="Final cumulative register in Wh, if completed.")
    energy_wh: int | None = Field(description="Consumed energy in Wh, if completed.")
    readings: list[ReadingObservation] = Field(description="Accepted cumulative meter readings.")
