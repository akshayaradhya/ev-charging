"""Persist and query the activity service's session event projection."""

from typing import Any
from uuid import UUID

from activity_service.models import Activity
from common.db import connect
from common.events import SessionEvent


def record_activity(event: SessionEvent) -> None:
    """Commit the event and its visible effect atomically, ignoring redelivery."""
    with connect() as conn:
        conn.execute(
            query="INSERT INTO session_activity (event_id, event_type, session_id, "
            "transaction_id, station_id, connector_id, occurred_at, energy_wh) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (event_id) DO NOTHING",
            params=(
                event.event_id,
                event.event_type,
                event.session_id,
                event.transaction_id,
                event.station_id,
                event.connector_id,
                event.occurred_at,
                event.energy_wh,
            ),
        )


def list_activity(station_id: UUID) -> list[Activity]:
    """Return up to 100 events in the order they were recorded."""
    with connect() as conn:
        rows: list[dict[str, Any]] = conn.execute(
            query="SELECT * FROM session_activity WHERE station_id = %s "
            "ORDER BY recorded_at DESC, event_id DESC LIMIT 100",
            params=(station_id,),
        ).fetchall()
    return [Activity.model_validate(obj=row) for row in rows]
