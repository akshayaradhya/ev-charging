"""Execute session decisions within their database and idempotency transactions."""

import logging
from datetime import datetime
from functools import partial
from typing import Any, Literal
from uuid import UUID, uuid4

import psycopg
from fastapi import HTTPException

from common.db import connect
from common.logging import log_event
from session_service.events import record_event
from session_service.models import MeterUpdate, SessionView, StartSession, StopSession
from session_service.operations import perform_once
from session_service.repository import latest_reading, locked_session, session_view

logger: logging.Logger = logging.getLogger("ev.session")


def log_result(operation: str, view: SessionView, operation_id: UUID | None) -> None:
    """Record a response only after the session transaction commits."""
    log_event(
        logger,
        logging.INFO,
        "session.operation_succeeded",
        operation=operation,
        operation_id=str(operation_id) if operation_id else None,
        session_id=str(view.id),
        station_id=str(view.station_id),
        transaction_id=view.transaction_id,
    )


def ready() -> dict[str, str]:
    """Report whether the session database can answer a query."""
    try:
        with connect() as conn:
            conn.execute(query="SELECT 1")
    except psycopg.Error as exc:
        raise HTTPException(
            status_code=503,
            detail="session database unavailable",
        ) from exc

    return {"status": "ready"}


def create_session(
    conn: psycopg.Connection[dict[str, Any]], data: StartSession, operation_id: UUID | None
) -> dict[str, Any]:
    """Insert a session using the caller's transaction and return its response snapshot."""
    tag: dict[str, Any] | None = conn.execute(
        query="SELECT active FROM charging_tags WHERE lower(id_tag) = lower(%s) FOR SHARE",
        params=(data.id_tag,),
    ).fetchone()
    authorization_status: str = "accepted" if tag is not None and tag["active"] else "invalid"
    row: dict[str, Any] | None = conn.execute(
        query="""INSERT INTO charging_sessions
           (id, station_id, connector_id, state, started_at, meter_start_wh, authorization_status)
           VALUES (%s, %s, %s, 'active', %s, %s, %s) RETURNING *""",
        params=(
            uuid4(),
            data.station_id,
            data.connector_id,
            data.started_at,
            data.meter_start_wh,
            authorization_status,
        ),
    ).fetchone()
    if row is None:
        raise RuntimeError("insert did not return a session")
    view: SessionView = session_view(conn=conn, row=row)
    record_event(conn=conn, view=view, event_type="session.started", operation_id=operation_id)
    return view.model_dump(mode="json")


def start(
    data: StartSession,
    operation_id: UUID | None = None,
) -> SessionView:
    """Commit a start once per internal key; the database arbitrates concurrent starts."""
    try:
        with connect() as conn:
            response: dict[str, Any] = perform_once(
                conn=conn,
                operation_id=operation_id,
                operation="start",
                request=data,
                apply=partial(create_session, conn=conn, data=data, operation_id=operation_id),
            )
            view: SessionView = SessionView.model_validate(obj=response)
        log_result(operation="start", view=view, operation_id=operation_id)
        return view
    except psycopg.errors.UniqueViolation as exc:
        if exc.diag.constraint_name != "one_active_session_per_connector":
            raise
        log_event(
            logger,
            logging.INFO,
            "session.operation_rejected",
            operation="start",
            operation_id=str(operation_id) if operation_id else None,
            station_id=str(data.station_id),
            status_code=409,
        )
        raise HTTPException(
            status_code=409, detail="connector already has an active session"
        ) from exc


def record_readings(
    conn: psycopg.Connection[dict[str, Any]], transaction_id: int, data: MeterUpdate
) -> dict[str, Any]:
    """Append an ordered batch using the caller's transaction and return its snapshot."""
    row: dict[str, Any] = locked_session(
        conn=conn, transaction_id=transaction_id, station_id=data.station_id
    )
    if row["connector_id"] != data.connector_id:
        raise HTTPException(status_code=409, detail="connector does not match transaction")
    previous_time: datetime
    previous_value: int
    previous_time, previous_value = latest_reading(conn=conn, row=row)
    for reading in data.readings:
        if reading.observed_at < previous_time or reading.energy_wh < previous_value:
            raise HTTPException(
                status_code=409, detail="readings must be time-ordered and nondecreasing"
            )
        conn.execute(
            query="INSERT INTO session_meter_readings (session_id, observed_at, energy_wh) "
            "VALUES (%s, %s, %s)",
            params=(row["id"], reading.observed_at, reading.energy_wh),
        )
        previous_time, previous_value = reading.observed_at, reading.energy_wh
    return session_view(conn=conn, row=row).model_dump(mode="json")


def add_readings(
    transaction_id: int,
    data: MeterUpdate,
    operation_id: UUID | None = None,
) -> SessionView:
    """Append a batch once per internal key, preserving its original response."""
    with connect() as conn:
        response: dict[str, Any] = perform_once(
            conn=conn,
            operation_id=operation_id,
            operation=f"readings:{transaction_id}",
            request=data,
            apply=partial(record_readings, conn=conn, transaction_id=transaction_id, data=data),
        )
        view: SessionView = SessionView.model_validate(obj=response)
    log_result(operation="readings", view=view, operation_id=operation_id)
    return view


def complete_session(
    conn: psycopg.Connection[dict[str, Any]],
    transaction_id: int,
    data: StopSession,
    operation_id: UUID | None,
) -> dict[str, Any]:
    """Persist a stop and its event using the caller's transaction."""
    row: dict[str, Any] = locked_session(
        conn=conn, transaction_id=transaction_id, station_id=data.station_id
    )
    previous_time: datetime
    previous_value: int
    previous_time, previous_value = latest_reading(conn=conn, row=row)
    if data.stopped_at < previous_time or data.meter_stop_wh < previous_value:
        raise HTTPException(
            status_code=409, detail="stop must not precede the latest accepted reading"
        )
    updated: dict[str, Any] | None = conn.execute(
        query="""UPDATE charging_sessions SET state = 'completed', stopped_at = %s,
           meter_stop_wh = %s WHERE id = %s RETURNING *""",
        params=(data.stopped_at, data.meter_stop_wh, row["id"]),
    ).fetchone()
    if updated is None:
        raise RuntimeError("session disappeared during stop")
    view: SessionView = session_view(conn=conn, row=updated)
    record_event(conn=conn, view=view, event_type="session.completed", operation_id=operation_id)
    return view.model_dump(mode="json")


def stop(
    transaction_id: int,
    data: StopSession,
    operation_id: UUID | None = None,
) -> SessionView:
    """Commit a stop once per internal key and replay its original response."""
    with connect() as conn:
        response: dict[str, Any] = perform_once(
            conn=conn,
            operation_id=operation_id,
            operation=f"stop:{transaction_id}",
            request=data,
            apply=partial(
                complete_session,
                conn=conn,
                transaction_id=transaction_id,
                data=data,
                operation_id=operation_id,
            ),
        )
        view: SessionView = SessionView.model_validate(obj=response)
    log_result(operation="stop", view=view, operation_id=operation_id)
    return view


def get_session(transaction_id: int) -> SessionView:
    """Return an authoritative session by its OCPP transaction ID."""
    with connect() as conn:
        row: dict[str, Any] | None = conn.execute(
            query="SELECT * FROM charging_sessions WHERE transaction_id = %s",
            params=(transaction_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="session not found")
        return session_view(conn=conn, row=row)


def list_sessions(
    station_id: UUID,
    state: Literal["active", "completed"] | None = None,
    before_transaction_id: int | None = None,
) -> list[SessionView]:
    """Return up to 100 station sessions, filtered and paged by transaction ID."""
    with connect() as conn:
        rows: list[dict[str, Any]] = conn.execute(
            query="SELECT * FROM charging_sessions WHERE station_id = %s "
            "AND (%s::text IS NULL OR state = %s) "
            "AND (%s::integer IS NULL OR transaction_id < %s) "
            "ORDER BY transaction_id DESC LIMIT 100",
            params=(station_id, state, state, before_transaction_id, before_transaction_id),
        ).fetchall()
        return [session_view(conn=conn, row=row) for row in rows]
