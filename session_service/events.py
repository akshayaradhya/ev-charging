"""Write lifecycle event intent in the session decision transaction."""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from common.events import SessionEvent
from session_service.models import SessionView


def record_event(
    conn: psycopg.Connection[dict[str, Any]],
    view: SessionView,
    event_type: Literal["session.started", "session.completed"],
    operation_id: UUID | None,
) -> None:
    """Persist one event with the session change; a rollback removes both."""
    event: SessionEvent = SessionEvent(
        event_id=uuid4(),
        event_type=event_type,
        session_id=view.id,
        transaction_id=view.transaction_id,
        station_id=view.station_id,
        connector_id=view.connector_id,
        occurred_at=datetime.now(UTC),
        operation_id=operation_id,
        energy_wh=view.energy_wh,
        authorization_status=view.authorization_status,
    )
    conn.execute(
        query="INSERT INTO session_outbox (event_id, payload) VALUES (%s, %s)",
        params=(event.event_id, Jsonb(event.model_dump(mode="json"))),
    )
