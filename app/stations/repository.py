"""Persist and resolve station observations for the charger gateway."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from common.db import connect
from common.events import StationEvent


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


def list_stations(after_id: UUID | None, limit: int) -> tuple[list[dict[str, Any]], UUID | None]:
    """Return a UUID-ordered page of stations and their latest connector observations."""
    with connect() as conn:
        rows: list[dict[str, Any]] = conn.execute(
            query="SELECT * FROM stations WHERE (%s::uuid IS NULL OR id > %s) ORDER BY id LIMIT %s",
            params=(after_id, after_id, limit + 1),
        ).fetchall()
        has_more: bool = len(rows) > limit
        page: list[dict[str, Any]] = rows[:limit]
        station_ids: list[UUID] = [row["id"] for row in page]
        connectors: list[dict[str, Any]] = conn.execute(
            query="SELECT station_id, connector_id, status, error_code, device_timestamp, "
            "received_at FROM connectors WHERE station_id = ANY(%s::uuid[]) "
            "ORDER BY station_id, connector_id",
            params=(station_ids,),
        ).fetchall()
        by_station: dict[UUID, list[dict[str, Any]]] = {
            station_id: [] for station_id in station_ids
        }
        for connector in connectors:
            by_station[connector["station_id"]].append(connector)
        for row in page:
            row["connectors"] = by_station[row["id"]]
        next_after: UUID | None = station_ids[-1] if has_more else None
    return page, next_after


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
    """Commit the transport observation and its event in one transaction."""
    with connect() as conn:
        row: dict[str, Any] | None = conn.execute(
            query="UPDATE stations SET connection_state = %s, connection_observed_at = now() "
            "WHERE ocpp_identity = %s RETURNING id, connection_observed_at",
            params=(state, ocpp_identity),
        ).fetchone()
        if row is not None:
            event_type: Literal["station.connected", "station.disconnected"] = (
                "station.connected" if state == "connected" else "station.disconnected"
            )
            event: StationEvent = StationEvent(
                event_id=uuid4(),
                event_type=event_type,
                station_id=row["id"],
                occurred_at=row["connection_observed_at"],
            )
            conn.execute(
                query="INSERT INTO station_outbox (event_id, payload) VALUES (%s, %s)",
                params=(event.event_id, Jsonb(obj=event.model_dump(mode="json"))),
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
    """Commit the latest physical connector report and its event together."""
    with connect() as conn:
        result: psycopg.Cursor[dict[str, Any]] = conn.execute(
            query="""UPDATE connectors SET status = %s, error_code = %s,
               device_timestamp = %s, received_at = now()
               WHERE station_id = (SELECT id FROM stations WHERE ocpp_identity = %s)
               AND connector_id = %s RETURNING station_id, received_at, device_timestamp""",
            params=(status, error_code, timestamp, ocpp_identity, connector_id),
        )
        row: dict[str, Any] | None = result.fetchone()
        if row is None:
            return False
        event: StationEvent = StationEvent(
            event_id=uuid4(),
            event_type="connector.status_reported",
            station_id=row["station_id"],
            occurred_at=row["received_at"],
            connector_id=connector_id,
            status=status,
            error_code=error_code,
            device_timestamp=row["device_timestamp"],
        )
        conn.execute(
            query="INSERT INTO station_outbox (event_id, payload) VALUES (%s, %s)",
            params=(event.event_id, Jsonb(obj=event.model_dump(mode="json"))),
        )
        return True
