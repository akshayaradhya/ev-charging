"""Operator API contracts for station registration and observations."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, StrictInt, field_validator


class Registration(BaseModel):
    """Operator-supplied OCPP identity and physical connector numbers."""

    ocpp_identity: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="Unique local OCPP charger identity.",
    )
    connectors: list[StrictInt] = Field(
        min_length=1, max_length=100, description="Distinct positive physical connector numbers."
    )

    @field_validator("connectors")
    @classmethod
    def valid_connectors(cls, value: list[int]) -> list[int]:
        """Reject duplicate IDs and values outside PostgreSQL's integer range."""
        if any(n <= 0 or n > 2_147_483_647 for n in value) or len(set(value)) != len(value):
            raise ValueError("connector IDs must be distinct positive 32-bit integers")
        return value


class RegisteredStation(Registration):
    """Station OCPP identity and connector numbers returned after a successful registration."""

    id: UUID = Field(description="Platform-assigned stable station identifier.")


class ConnectorObservation(BaseModel):
    """Most recently received status report for one registered connector."""

    connector_id: int = Field(description="Physical connector number within this station.")
    status: str | None = Field(
        description="Last charger-reported OCPP status, or null before a report."
    )
    error_code: str | None = Field(description="Error code accompanying the last status report.")
    device_timestamp: datetime | None = Field(description="Charger observation time, if provided.")
    received_at: datetime | None = Field(description="Time the platform received the last report.")


class StationObservation(BaseModel):
    """Persisted registration and last-known observations; these may be stale."""

    id: UUID = Field(description="Platform-assigned station identifier.")
    ocpp_identity: str = Field(description="Registered OCPP charger identity.")
    boot_at: datetime | None = Field(description="Time of the last accepted boot.")
    connection_state: Literal["unknown", "connected", "disconnected"] = Field(
        description="Last observed transport state, not a health guarantee."
    )
    connection_observed_at: datetime | None = Field(
        description="Time of the last connection event or startup reconciliation."
    )
    connectors: list[ConnectorObservation] = Field(
        description="Registered connectors and their last reports."
    )
