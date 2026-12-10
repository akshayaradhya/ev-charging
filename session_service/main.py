"""Persist charging transactions and expose their authoritative state over HTTP.

This internal service trusts the gateway to resolve station/connector identities. It
owns its tables and uses database constraints and row locks for session decisions.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

import psycopg
from fastapi import FastAPI, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, field_validator

from app.db import connect
from migrations.runner import migrate
from session_service.operations import perform_once


def initialize() -> None:
    """Apply pending migrations for the session-owned schema."""
    migrate("session")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Ensure session storage is ready before accepting requests."""
    await run_in_threadpool(initialize)
    yield


app: FastAPI = FastAPI(title="Charging session service", lifespan=lifespan)


class StartSession(BaseModel):
    """Trusted gateway request to record a simulated charging start."""

    station_id: UUID
    connector_id: int = Field(gt=0, le=2_147_483_647)
    started_at: datetime
    meter_start_wh: int = Field(ge=0, le=2_147_483_647)

    @field_validator("started_at")
    @classmethod
    def timezone_required(cls, value: datetime) -> datetime:
        """Require an unambiguous device observation time."""
        if value.utcoffset() is None:
            raise ValueError("timestamp must include a timezone")
        return value


class MeterReading(BaseModel):
    """One cumulative imported-energy reading in whole watt-hours."""

    observed_at: datetime
    energy_wh: int = Field(ge=0, le=2_147_483_647)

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
    meter_stop_wh: int = Field(ge=0, le=2_147_483_647)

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
    started_at: datetime
    meter_start_wh: int
    stopped_at: datetime | None
    meter_stop_wh: int | None
    energy_wh: int | None
    readings: list[ReadingView]


@app.get("/health/ready")
def ready() -> dict[str, str]:
    """Confirm that the session database can answer a query."""
    with connect() as conn:
        conn.execute("SELECT 1")
    return {"status": "ready"}


def session_view(conn: psycopg.Connection[dict[str, Any]], row: dict[str, Any]) -> SessionView:
    """Assemble a typed response from a session row and its stored readings."""
    readings: list[dict[str, Any]] = conn.execute(
        "SELECT observed_at, received_at, energy_wh FROM session_meter_readings "
        "WHERE session_id = %s ORDER BY id",
        (row["id"],),
    ).fetchall()
    row["energy_wh"] = (
        row["meter_stop_wh"] - row["meter_start_wh"] if row["meter_stop_wh"] is not None else None
    )
    row["readings"] = readings
    return SessionView.model_validate(row)


def locked_session(
    conn: psycopg.Connection[dict[str, Any]], transaction_id: int, station_id: UUID
) -> dict[str, Any]:
    """Lock a station-owned transaction while validating and applying an update."""
    row: dict[str, Any] | None = conn.execute(
        "SELECT * FROM charging_sessions WHERE transaction_id = %s AND station_id = %s FOR UPDATE",
        (transaction_id, station_id),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "transaction not found for station")
    if row["state"] != "active":
        raise HTTPException(409, "transaction is not active")
    return row


def latest_reading(
    conn: psycopg.Connection[dict[str, Any]], row: dict[str, Any]
) -> tuple[datetime, int]:
    """Return the latest accepted reading, or the start values if none exists."""
    last: dict[str, Any] | None = conn.execute(
        "SELECT observed_at, energy_wh FROM session_meter_readings WHERE session_id = %s "
        "ORDER BY id DESC LIMIT 1",
        (row["id"],),
    ).fetchone()
    if last is None:
        return row["started_at"], row["meter_start_wh"]
    return last["observed_at"], last["energy_wh"]


@app.post("/sessions", status_code=201, response_model=SessionView)
def start(
    data: StartSession,
    operation_id: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> SessionView:
    """Commit a start once per internal key; the database arbitrates concurrent starts."""
    try:
        with connect() as conn:

            def apply() -> dict[str, Any]:
                """Create the session and return its original response snapshot."""
                row: dict[str, Any] | None = conn.execute(
                    """INSERT INTO charging_sessions
                       (id, station_id, connector_id, state, started_at, meter_start_wh)
                       VALUES (%s, %s, %s, 'active', %s, %s) RETURNING *""",
                    (
                        uuid4(),
                        data.station_id,
                        data.connector_id,
                        data.started_at,
                        data.meter_start_wh,
                    ),
                ).fetchone()
                if row is None:
                    raise RuntimeError("insert did not return a session")
                return session_view(conn, row).model_dump(mode="json")

            response: dict[str, Any] = perform_once(conn, operation_id, "start", data, apply)
            view: SessionView = SessionView.model_validate(response)
        return view
    except psycopg.errors.UniqueViolation as exc:
        if exc.diag.constraint_name != "one_active_session_per_connector":
            raise
        raise HTTPException(409, "connector already has an active session") from exc


@app.post("/sessions/{transaction_id}/readings", response_model=SessionView)
def add_readings(
    transaction_id: int,
    data: MeterUpdate,
    operation_id: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> SessionView:
    """Append a batch once per internal key, preserving its original response."""
    with connect() as conn:

        def apply() -> dict[str, Any]:
            """Validate and commit the ordered readings as one batch."""
            row: dict[str, Any] = locked_session(conn, transaction_id, data.station_id)
            if row["connector_id"] != data.connector_id:
                raise HTTPException(409, "connector does not match transaction")
            previous_time, previous_value = latest_reading(conn, row)
            for reading in data.readings:
                if reading.observed_at < previous_time or reading.energy_wh < previous_value:
                    raise HTTPException(409, "readings must be time-ordered and nondecreasing")
                conn.execute(
                    "INSERT INTO session_meter_readings (session_id, observed_at, energy_wh) "
                    "VALUES (%s, %s, %s)",
                    (row["id"], reading.observed_at, reading.energy_wh),
                )
                previous_time, previous_value = reading.observed_at, reading.energy_wh
            return session_view(conn, row).model_dump(mode="json")

        response: dict[str, Any] = perform_once(
            conn, operation_id, f"readings:{transaction_id}", data, apply
        )
        return SessionView.model_validate(response)


@app.post("/sessions/{transaction_id}/stop", response_model=SessionView)
def stop(
    transaction_id: int,
    data: StopSession,
    operation_id: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
) -> SessionView:
    """Commit a stop once per internal key and replay its original response."""
    with connect() as conn:

        def apply() -> dict[str, Any]:
            """Validate and persist the final cumulative meter value."""
            row: dict[str, Any] = locked_session(conn, transaction_id, data.station_id)
            previous_time, previous_value = latest_reading(conn, row)
            if data.stopped_at < previous_time or data.meter_stop_wh < previous_value:
                raise HTTPException(409, "stop must not precede the latest accepted reading")
            updated: dict[str, Any] | None = conn.execute(
                """UPDATE charging_sessions SET state = 'completed', stopped_at = %s,
                   meter_stop_wh = %s WHERE id = %s RETURNING *""",
                (data.stopped_at, data.meter_stop_wh, row["id"]),
            ).fetchone()
            if updated is None:
                raise RuntimeError("session disappeared during stop")
            return session_view(conn, updated).model_dump(mode="json")

        response: dict[str, Any] = perform_once(
            conn, operation_id, f"stop:{transaction_id}", data, apply
        )
        return SessionView.model_validate(response)


@app.get("/sessions/{transaction_id}", response_model=SessionView)
def get_session(transaction_id: int) -> SessionView:
    """Return an authoritative session by its OCPP transaction ID."""
    with connect() as conn:
        row: dict[str, Any] | None = conn.execute(
            "SELECT * FROM charging_sessions WHERE transaction_id = %s", (transaction_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "session not found")
        return session_view(conn, row)


@app.get("/stations/{station_id}/sessions", response_model=list[SessionView])
def list_sessions(station_id: UUID) -> list[SessionView]:
    """Return the latest 100 sessions to help operators inspect uncertain starts."""
    with connect() as conn:
        rows: list[dict[str, Any]] = conn.execute(
            "SELECT * FROM charging_sessions WHERE station_id = %s "
            "ORDER BY transaction_id DESC LIMIT 100",
            (station_id,),
        ).fetchall()
        return [session_view(conn, row) for row in rows]
