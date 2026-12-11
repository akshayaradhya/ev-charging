"""Queries used to validate and assemble session transactions."""

from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from fastapi import HTTPException

from session_service.models import SessionView


def session_view(conn: psycopg.Connection[dict[str, Any]], row: dict[str, Any]) -> SessionView:
    """Assemble a typed response from a session row and its stored readings."""
    readings: list[dict[str, Any]] = conn.execute(
        query="SELECT observed_at, received_at, energy_wh FROM session_meter_readings "
        "WHERE session_id = %s ORDER BY id",
        params=(row["id"],),
    ).fetchall()
    row["energy_wh"] = (
        row["meter_stop_wh"] - row["meter_start_wh"] if row["meter_stop_wh"] is not None else None
    )
    row["readings"] = readings
    return SessionView.model_validate(obj=row)


def locked_session(
    conn: psycopg.Connection[dict[str, Any]], transaction_id: int, station_id: UUID
) -> dict[str, Any]:
    """Lock a station-owned transaction while validating and applying an update."""
    row: dict[str, Any] | None = conn.execute(
        query=(
            "SELECT * FROM charging_sessions WHERE transaction_id = %s "
            "AND station_id = %s FOR UPDATE"
        ),
        params=(transaction_id, station_id),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="transaction not found for station")
    if row["state"] != "active":
        raise HTTPException(status_code=409, detail="transaction is not active")
    return row


def latest_reading(
    conn: psycopg.Connection[dict[str, Any]], row: dict[str, Any]
) -> tuple[datetime, int]:
    """Return the latest accepted reading, or the start values if none exists."""
    last: dict[str, Any] | None = conn.execute(
        query="SELECT observed_at, energy_wh FROM session_meter_readings WHERE session_id = %s "
        "ORDER BY id DESC LIMIT 1",
        params=(row["id"],),
    ).fetchone()
    if last is None:
        return row["started_at"], row["meter_start_wh"]
    return last["observed_at"], last["energy_wh"]
