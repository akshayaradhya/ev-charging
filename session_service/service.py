"""Execute session decisions within their database and idempotency transactions."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
from fastapi import HTTPException

from common.db import connect
from session_service.models import MeterUpdate, SessionView, StartSession, StopSession
from session_service.operations import perform_once
from session_service.repository import latest_reading, locked_session, session_view


def ready() -> dict[str, str]:
    """Confirm that the session database can answer a query."""
    with connect() as conn:
        conn.execute("SELECT 1")
    return {"status": "ready"}


def start(
    data: StartSession,
    operation_id: UUID | None = None,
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


def add_readings(
    transaction_id: int,
    data: MeterUpdate,
    operation_id: UUID | None = None,
) -> SessionView:
    """Append a batch once per internal key, preserving its original response."""
    with connect() as conn:

        def apply() -> dict[str, Any]:
            """Validate and commit the ordered readings as one batch."""
            row: dict[str, Any] = locked_session(conn, transaction_id, data.station_id)
            if row["connector_id"] != data.connector_id:
                raise HTTPException(409, "connector does not match transaction")
            previous_time: datetime
            previous_value: int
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


def stop(
    transaction_id: int,
    data: StopSession,
    operation_id: UUID | None = None,
) -> SessionView:
    """Commit a stop once per internal key and replay its original response."""
    with connect() as conn:

        def apply() -> dict[str, Any]:
            """Validate and persist the final cumulative meter value."""
            row: dict[str, Any] = locked_session(conn, transaction_id, data.station_id)
            previous_time: datetime
            previous_value: int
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


def get_session(transaction_id: int) -> SessionView:
    """Return an authoritative session by its OCPP transaction ID."""
    with connect() as conn:
        row: dict[str, Any] | None = conn.execute(
            "SELECT * FROM charging_sessions WHERE transaction_id = %s", (transaction_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "session not found")
        return session_view(conn, row)


def list_sessions(station_id: UUID) -> list[SessionView]:
    """Return the latest 100 sessions to help operators inspect uncertain starts."""
    with connect() as conn:
        rows: list[dict[str, Any]] = conn.execute(
            "SELECT * FROM charging_sessions WHERE station_id = %s "
            "ORDER BY transaction_id DESC LIMIT 100",
            (station_id,),
        ).fetchall()
        return [session_view(conn, row) for row in rows]
