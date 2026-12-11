"""Persist and resolve station observations for the charger gateway."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import psycopg

from common.db import connect


def register_station(station_id: UUID, ocpp_identity: str, connectors: list[int]) -> None:
    """Insert a station and its connectors in one database transaction."""
    with connect() as conn:
        conn.execute(
            query="INSERT INTO stations (id, ocpp_identity) VALUES (%s, %s)",
            params=(station_id, ocpp_identity),
        )
        for connector in connectors:
            conn.execute(
                query="INSERT INTO connectors (station_id, connector_id) VALUES (%s, %s)",
                params=(station_id, connector),
            )


def find_station(station_id: UUID) -> dict[str, Any] | None:
    """Load a station with its registered connectors, or return None if absent."""
    with connect() as conn:
        row: dict[str, Any] | None = conn.execute(
            query="SELECT * FROM stations WHERE id = %s", params=(station_id,)
        ).fetchone()
        if row is None:
            return None
        row["connectors"] = conn.execute(
            query="""SELECT connector_id, status, error_code, device_timestamp, received_at
               FROM connectors WHERE station_id = %s ORDER BY connector_id""",
            params=(station_id,),
        ).fetchall()
    return row


def station_exists(ocpp_identity: str) -> bool:
    """Check whether an OCPP identity has been registered."""
    with connect() as conn:
        return (
            conn.execute(
                query="SELECT 1 FROM stations WHERE ocpp_identity = %s", params=(ocpp_identity,)
            ).fetchone()
            is not None
        )


def resolve_station(ocpp_identity: str, connector_id: int | None = None) -> UUID | None:
    """Resolve a registered OCPP identity and optionally its physical connector."""
    with connect() as conn:
        row: dict[str, Any] | None = conn.execute(
            query="""SELECT s.id FROM stations s WHERE s.ocpp_identity = %s AND
               (%s::integer IS NULL OR EXISTS (SELECT 1 FROM connectors c
               WHERE c.station_id = s.id AND c.connector_id = %s))""",
            params=(ocpp_identity, connector_id, connector_id),
        ).fetchone()
        return UUID(str(row["id"])) if row else None


def record_connection(ocpp_identity: str, state: Literal["connected", "disconnected"]) -> None:
    """Persist the latest transport observation for a registered station."""
    with connect() as conn:
        conn.execute(
            query="UPDATE stations SET connection_state = %s, connection_observed_at = now() "
            "WHERE ocpp_identity = %s",
            params=(state, ocpp_identity),
        )


def record_boot(ocpp_identity: str, observed_at: datetime) -> None:
    """Persist the server's receipt time before accepting the boot."""
    with connect() as conn:
        conn.execute(
            query="UPDATE stations SET boot_at = %s WHERE ocpp_identity = %s",
            params=(observed_at, ocpp_identity),
        )


def record_status(
    ocpp_identity: str, connector_id: int, error_code: str, status: str, timestamp: str | None
) -> bool:
    """Store the latest received physical connector report, returning whether it exists."""
    with connect() as conn:
        result: psycopg.Cursor[dict[str, Any]] = conn.execute(
            query="""UPDATE connectors SET status = %s, error_code = %s,
               device_timestamp = %s, received_at = now()
               WHERE station_id = (SELECT id FROM stations WHERE ocpp_identity = %s)
               AND connector_id = %s""",
            params=(status, error_code, timestamp, ocpp_identity, connector_id),
        )
        return result.rowcount == 1
