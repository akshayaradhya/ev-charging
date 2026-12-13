"""Exercise event delivery, duplicates and recovery across the broker and database."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from activity_service.api import activity
from activity_service.main import app
from activity_service.repository import record_activity
from common.broker import QUEUE, connect_broker, declare_queue
from common.events import SessionEvent
from migrations.runner import migrate
from session_service.models import StartSession, StopSession
from session_service.publisher import publish_one
from session_service.service import start, stop


def test_delivery_recovery_and_deduplication(isolated_database: str) -> None:
    """A post-confirm publisher failure and an unacked delivery do not lose or duplicate history."""
    migrate(service="session")
    migrate(service="activity")
    station_id = uuid4()
    operation_id = uuid4()
    started_at = datetime.now(UTC)
    session = start(
        data=StartSession(
            station_id=station_id, connector_id=1, started_at=started_at, meter_start_wh=100
        ),
        operation_id=operation_id,
    )
    assert (
        start(
            data=StartSession(
                station_id=station_id, connector_id=1, started_at=started_at, meter_start_wh=100
            ),
            operation_id=operation_id,
        ).id
        == session.id
    )
    with pytest.raises(HTTPException):
        start(
            data=StartSession(
                station_id=station_id, connector_id=1, started_at=started_at, meter_start_wh=100
            )
        )
    stop(
        transaction_id=session.transaction_id,
        data=StopSession(station_id=station_id, stopped_at=started_at, meter_stop_wh=150),
    )
    assert activity(station_id=station_id) == []
    connection: Any = connect_broker()
    channel: Any = connection.channel()
    declare_queue(channel=channel)
    channel.queue_purge(queue=QUEUE)
    channel.confirm_delivery()

    class FailAfterPublish:
        """Simulate termination after the broker confirms and before database commit."""

        def basic_publish(self, **kwargs: Any) -> None:
            channel.basic_publish(**kwargs)
            raise RuntimeError("publisher interrupted")

    with pytest.raises(RuntimeError, match="publisher interrupted"):
        publish_one(channel=FailAfterPublish())
    assert publish_one(channel=channel)
    assert publish_one(channel=channel)
    assert not publish_one(channel=channel)

    method: Any
    properties: Any
    body: bytes
    method, properties, body = channel.basic_get(queue=QUEUE, auto_ack=False)
    assert method is not None
    first: SessionEvent = SessionEvent.model_validate_json(body)
    record_activity(event=first)
    connection.close()  # Consumer died after committing and before acknowledging.

    connection = connect_broker()
    try:
        channel = connection.channel()
        declare_queue(channel=channel)
        for _ in range(3):
            method, properties, body = channel.basic_get(queue=QUEUE, auto_ack=False)
            assert method is not None
            record_activity(event=SessionEvent.model_validate_json(body))
            channel.basic_ack(delivery_tag=method.delivery_tag)
        entries = activity(station_id=station_id)
        assert len(entries) == 2
        assert {entry.event_type for entry in entries} == {"session.started", "session.completed"}
        assert (
            next(entry.energy_wh for entry in entries if entry.event_type == "session.completed")
            == 50
        )
        with TestClient(app=app) as client:
            response = client.get(url=f"/stations/{station_id}/activity")
        assert response.status_code == 200
        assert {item["event_type"] for item in response.json()} == {
            "session.started",
            "session.completed",
        }
        assert channel.basic_get(queue=QUEUE, auto_ack=False)[0] is None
    finally:
        connection.close()


def test_consumer_process_restart_processes_queued_event(isolated_database: str) -> None:
    """A restarted consumer processes an event published while it was stopped."""
    import subprocess
    import sys
    import time

    migrate(service="session")
    migrate(service="activity")
    station_id = uuid4()
    started_at = datetime.now(UTC)
    connection: Any = connect_broker()
    channel: Any = connection.channel()
    declare_queue(channel=channel)
    channel.queue_purge(queue=QUEUE)
    channel.confirm_delivery()

    def wait_for_count(expected: int, process: subprocess.Popen[bytes]) -> None:
        """Wait for the projection while detecting early consumer failure."""
        deadline: float = time.monotonic() + 15
        while time.monotonic() < deadline:
            assert process.poll() is None
            if len(activity(station_id=station_id)) == expected:
                return
            time.sleep(0.1)
        pytest.fail(f"activity did not reach {expected} entries")

    def launch() -> subprocess.Popen[bytes]:
        """Start an independent consumer using the isolated database and broker."""
        return subprocess.Popen(
            args=[sys.executable, "-m", "activity_service.consumer"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    try:
        session = start(
            data=StartSession(
                station_id=station_id, connector_id=1, started_at=started_at, meter_start_wh=100
            )
        )
        assert publish_one(channel=channel)
        worker: subprocess.Popen[bytes] = launch()
        try:
            wait_for_count(expected=1, process=worker)
        finally:
            worker.terminate()
            worker.wait(timeout=10)
        stop(
            transaction_id=session.transaction_id,
            data=StopSession(station_id=station_id, stopped_at=started_at, meter_stop_wh=150),
        )
        assert publish_one(channel=channel)
        worker = launch()
        try:
            wait_for_count(expected=2, process=worker)
        finally:
            worker.terminate()
            worker.wait(timeout=10)
        assert {item.event_type for item in activity(station_id=station_id)} == {
            "session.started",
            "session.completed",
        }
    finally:
        connection.close()
