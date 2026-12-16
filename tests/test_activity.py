"""Exercise event delivery, duplicates and recovery across the broker and database."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from activity_service.api import activity
from activity_service.consumer import consume
from activity_service.main import app
from activity_service.repository import record_activity
from common.broker import QUARANTINE_QUEUE, QUEUE, connect_broker, declare_queue
from common.db import connect
from common.events import SessionEvent
from migrations.runner import migrate
from session_service.models import StartSession, StopSession
from session_service.publisher import publish_one
from session_service.service import start, stop


def test_invalid_event_is_quarantined_and_next_event_is_processed(isolated_database: str) -> None:
    """Preserve invalid bytes and continue processing subsequent valid events."""
    import time

    import pika

    migrate(service="activity")
    station_id: UUID = uuid4()
    event: dict[str, Any] = {
        "event_id": str(uuid4()),
        "event_type": "station.connected",
        "station_id": str(station_id),
        "occurred_at": datetime.now(UTC).isoformat(),
        "source": "station-gateway",
        "version": 1,
    }
    connection: Any = connect_broker()
    try:
        channel: Any = connection.channel()
        declare_queue(channel=channel)
        channel.queue_declare(queue=QUARANTINE_QUEUE, durable=True)
        channel.queue_purge(queue=QUEUE)
        channel.queue_purge(queue=QUARANTINE_QUEUE)
        channel.confirm_delivery()
        channel.basic_publish(
            exchange="",
            routing_key=QUEUE,
            body=b"not json",
            properties=pika.BasicProperties(message_id="invalid", expiration="1000"),
            mandatory=True,
        )
        import json

        channel.basic_publish(
            exchange="",
            routing_key=QUEUE,
            body=json.dumps(event).encode(),
            properties=pika.BasicProperties(delivery_mode=2),
            mandatory=True,
        )
        for _ in range(2):
            method: Any
            properties: Any
            body: bytes
            method, properties, body = channel.basic_get(queue=QUEUE, auto_ack=False)
            assert method is not None
            consume(channel=channel, method=method, properties=properties, body=body)
        assert len(activity(station_id=station_id)) == 1
        time.sleep(1.1)
        method, properties, body = channel.basic_get(queue=QUARANTINE_QUEUE, auto_ack=False)
        assert method is not None and body == b"not json"
        assert properties.message_id == "invalid" and properties.delivery_mode == 2
        assert properties.expiration is None
        channel.basic_ack(delivery_tag=method.delivery_tag)
        assert channel.basic_get(queue=QUEUE, auto_ack=False)[0] is None
    finally:
        connection.close()


def test_quarantine_failure_does_not_acknowledge_invalid_event() -> None:
    """Leave the original delivery outstanding when quarantine publication fails."""
    from types import SimpleNamespace

    import pika

    class FailingChannel:
        """Model a rejected or unconfirmed quarantine publication."""

        def basic_publish(self, **kwargs: Any) -> None:
            raise RuntimeError("publication failed")

        def basic_ack(self, delivery_tag: int) -> None:
            pytest.fail("Original event was acknowledged")

    with pytest.raises(RuntimeError, match="publication failed"):
        consume(
            channel=FailingChannel(),
            method=SimpleNamespace(delivery_tag=1),
            properties=pika.BasicProperties(),
            body=b"invalid",
        )


def test_delivery_recovery_and_deduplication(isolated_database: str) -> None:
    """A post-confirm publisher failure and an unacked delivery do not lose or duplicate history."""
    migrate(service="session")
    with connect() as conn:
        conn.execute(
            query="INSERT INTO charging_tags (id_tag, active, version) VALUES (%s, %s, 1)",
            params=("DEMO", True),
        )
    migrate(service="activity")
    station_id = uuid4()
    operation_id = uuid4()
    started_at = datetime.now(UTC)
    session = start(
        data=StartSession(
            station_id=station_id,
            connector_id=1,
            started_at=started_at,
            meter_start_wh=100,
            id_tag="DEMO",
        ),
        operation_id=operation_id,
    )
    assert (
        start(
            data=StartSession(
                station_id=station_id,
                connector_id=1,
                started_at=started_at,
                meter_start_wh=100,
                id_tag="DEMO",
            ),
            operation_id=operation_id,
        ).id
        == session.id
    )
    with pytest.raises(HTTPException):
        start(
            data=StartSession(
                station_id=station_id,
                connector_id=1,
                started_at=started_at,
                meter_start_wh=100,
                id_tag="DEMO",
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
    with connect() as conn:
        conn.execute(
            query="INSERT INTO charging_tags (id_tag, active, version) VALUES (%s, %s, 1)",
            params=("DEMO", True),
        )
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
                station_id=station_id,
                connector_id=1,
                started_at=started_at,
                meter_start_wh=100,
                id_tag="DEMO",
            )
        )
        assert publish_one(channel=channel)
        consumer: subprocess.Popen[bytes] = launch()
        try:
            wait_for_count(expected=1, process=consumer)
        finally:
            consumer.terminate()
            consumer.wait(timeout=10)
        stop(
            transaction_id=session.transaction_id,
            data=StopSession(station_id=station_id, stopped_at=started_at, meter_stop_wh=150),
        )
        assert publish_one(channel=channel)
        consumer = launch()
        try:
            wait_for_count(expected=2, process=consumer)
        finally:
            consumer.terminate()
            consumer.wait(timeout=10)
        assert {item.event_type for item in activity(station_id=station_id)} == {
            "session.started",
            "session.completed",
        }
    finally:
        connection.close()


def test_station_observations_and_session_timeline(isolated_database: str) -> None:
    """Run the actual gateway, publishers and consumer and query the combined history."""
    import subprocess
    import sys
    import time

    import httpx

    from tests.test_end_to_end import free_port, start_server, stop_server

    migrate(service="station")
    migrate(service="session")
    with connect() as conn:
        conn.execute(
            query="INSERT INTO charging_tags (id_tag, active, version) VALUES (%s, %s, 1)",
            params=("DEMO", True),
        )
    migrate(service="activity")
    broker: Any = connect_broker()
    channel: Any = broker.channel()
    declare_queue(channel=channel)
    channel.queue_purge(queue=QUEUE)
    broker.close()
    port: int = free_port()
    session_port: int = free_port()
    service: subprocess.Popen[bytes] = start_server(
        port=session_port, module="session_service.main:app"
    )
    gateway: subprocess.Popen[bytes] | None = None
    processes: list[subprocess.Popen[bytes]] = []
    try:
        gateway = start_server(port=port, session_url=f"http://127.0.0.1:{session_port}")
        for module in (
            "session_service.publisher",
            "app.stations.publisher",
            "activity_service.consumer",
        ):
            processes.append(
                subprocess.Popen(
                    args=[sys.executable, "-m", module],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            )
        identity: str = f"timeline-{uuid4().hex}"
        response: httpx.Response = httpx.post(
            url=f"http://127.0.0.1:{port}/stations",
            json={"ocpp_identity": identity, "connectors": [1]},
        )
        assert response.status_code == 201
        station_id: str = response.json()["id"]
        result: subprocess.CompletedProcess[str] = subprocess.run(
            args=[
                sys.executable,
                "-m",
                "app.simulator",
                "--url",
                f"ws://127.0.0.1:{port}/ocpp",
                "--ocpp-identity",
                identity,
                "--hold",
                "0",
                "--session",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        assert "Completed transaction:" in result.stdout
        deadline: float = time.monotonic() + 20
        with TestClient(app=app) as client:
            while time.monotonic() < deadline:
                assert all(process.poll() is None for process in processes)
                response = client.get(url=f"/stations/{station_id}/activity")
                assert response.status_code == 200
                entries: list[dict[str, Any]] = response.json()
                if len(entries) >= 5:
                    break
                time.sleep(0.1)
        assert {item["event_type"] for item in entries} == {
            "station.connected",
            "connector.status_reported",
            "session.started",
            "session.completed",
            "station.disconnected",
        }
        status: dict[str, Any] = next(
            item for item in entries if item["event_type"] == "connector.status_reported"
        )
        assert status["source"] == "station-gateway"
        assert status["connector_id"] == 1 and status["status"] == "Available"
        assert status["error_code"] == "NoError"
        assert status["session_id"] is None
        assert (
            next(item["energy_wh"] for item in entries if item["event_type"] == "session.completed")
            == 3500
        )
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            process.wait(timeout=10)
        if gateway is not None:
            stop_server(process=gateway)
        stop_server(process=service)


def test_observation_and_event_roll_back_together(isolated_database: str) -> None:
    """A failing outbox insert cannot leave a committed connection or connector observation."""
    import psycopg

    from app.stations.repository import (
        find_station,
        record_connection,
        record_status,
        register_station,
    )
    from common.db import connect

    migrate(service="station")
    station_id = uuid4()
    register_station(station_id=station_id, ocpp_identity="rollback", connectors=[1])
    with connect() as conn:
        conn.execute(query="ALTER TABLE station_outbox ADD CONSTRAINT reject_event CHECK (false)")
    with pytest.raises(psycopg.errors.CheckViolation):
        record_connection(ocpp_identity="rollback", state="connected")
    with pytest.raises(psycopg.errors.CheckViolation):
        record_status(
            ocpp_identity="rollback",
            connector_id=1,
            error_code="NoError",
            status="Available",
            timestamp=None,
        )
    station: dict[str, Any] | None = find_station(station_id=station_id)
    assert station is not None
    assert station["connection_state"] == "unknown"
    assert station["connectors"][0]["status"] is None
    with connect() as conn:
        count: dict[str, Any] | None = conn.execute(
            query="SELECT count(*) AS count FROM station_outbox"
        ).fetchone()
        assert count is not None and count["count"] == 0


def test_disconnect_preserves_active_session_and_reported_fault(isolated_database: str) -> None:
    """Record the observation without inventing a stop or losing device report details."""
    from app.stations.repository import record_connection, record_status, register_station
    from common.db import connect
    from common.events import EVENT_ADAPTER, StationEvent
    from session_service.service import get_session

    migrate(service="station")
    migrate(service="session")
    with connect() as conn:
        conn.execute(
            query="INSERT INTO charging_tags (id_tag, active, version) VALUES (%s, %s, 1)",
            params=("DEMO", True),
        )
    station_id: UUID = uuid4()
    register_station(station_id=station_id, ocpp_identity="fault", connectors=[1])
    record_connection(ocpp_identity="fault", state="connected")
    session = start(
        data=StartSession(
            station_id=station_id,
            connector_id=1,
            started_at=datetime.now(UTC),
            meter_start_wh=10,
            id_tag="DEMO",
        )
    )
    assert record_status(
        ocpp_identity="fault",
        connector_id=1,
        error_code="GroundFailure",
        status="Faulted",
        timestamp="2026-01-01T12:00:00Z",
    )
    record_connection(ocpp_identity="fault", state="disconnected")
    assert get_session(transaction_id=session.transaction_id).state == "active"
    with connect() as conn:
        rows: list[dict[str, Any]] = conn.execute(
            query="SELECT payload FROM station_outbox ORDER BY created_at, event_id"
        ).fetchall()
    events: list[StationEvent] = []
    for row in rows:
        event = EVENT_ADAPTER.validate_python(row["payload"])
        assert isinstance(event, StationEvent)
        events.append(event)
    assert {event.event_type for event in events} == {
        "station.connected",
        "station.disconnected",
        "connector.status_reported",
    }
    report: StationEvent = next(
        event for event in events if event.event_type == "connector.status_reported"
    )
    assert report.status == "Faulted" and report.error_code == "GroundFailure"
    assert report.device_timestamp == datetime(2026, 1, 1, 12, tzinfo=UTC)


def test_station_publication_retry_is_deduplicated(isolated_database: str) -> None:
    """A station publisher failure after broker confirmation keeps the same event pending."""
    from app.stations.repository import record_connection, register_station
    from common.events import EVENT_ADAPTER
    from common.outbox import publish_one as publish_outbox

    migrate(service="station")
    migrate(service="activity")
    station_id: UUID = uuid4()
    register_station(station_id=station_id, ocpp_identity="station-retry", connectors=[1])
    record_connection(ocpp_identity="station-retry", state="connected")
    connection: Any = connect_broker()
    try:
        channel: Any = connection.channel()
        declare_queue(channel=channel)
        channel.queue_purge(queue=QUEUE)
        channel.confirm_delivery()

        class FailAfterPublish:
            """Raise after the broker confirms publication, before the outbox commit."""

            def basic_publish(self, **kwargs: Any) -> None:
                channel.basic_publish(**kwargs)
                raise RuntimeError("publisher interrupted")

        with pytest.raises(RuntimeError, match="publisher interrupted"):
            publish_outbox(channel=FailAfterPublish(), owner="station")
        assert publish_outbox(channel=channel, owner="station")
        assert not publish_outbox(channel=channel, owner="station")
        for _ in range(2):
            method: Any
            properties: Any
            body: bytes
            method, properties, body = channel.basic_get(queue=QUEUE, auto_ack=False)
            assert method is not None
            record_activity(event=EVENT_ADAPTER.validate_json(body))
            channel.basic_ack(delivery_tag=method.delivery_tag)
        entries = activity(station_id=station_id)
        assert len(entries) == 1
        assert entries[0].event_type == "station.connected"
    finally:
        connection.close()


def test_incomplete_station_event_is_rejected() -> None:
    """The activity consumer cannot accept a status event missing its report."""
    from pydantic import ValidationError

    from common.events import EVENT_ADAPTER

    with pytest.raises(ValidationError):
        EVENT_ADAPTER.validate_python(
            {
                "event_id": str(uuid4()),
                "event_type": "connector.status_reported",
                "station_id": str(uuid4()),
                "occurred_at": datetime.now(UTC).isoformat(),
            }
        )


def test_activity_records_authorization_and_accepts_legacy_events(isolated_database: str) -> None:
    """New session events preserve their decision; old events remain distinguishable."""
    migrate(service="session")
    migrate(service="activity")
    station_id: UUID = uuid4()
    started_at: datetime = datetime.now(UTC)
    session = start(
        data=StartSession(
            station_id=station_id,
            connector_id=1,
            started_at=started_at,
            meter_start_wh=100,
            id_tag="UNKNOWN",
        )
    )
    assert session.authorization_status == "invalid"
    with connect() as conn:
        row: dict[str, Any] | None = conn.execute(
            query="SELECT payload FROM session_outbox WHERE payload->>'session_id' = %s",
            params=(str(session.id),),
        ).fetchone()
    assert row is not None
    event: SessionEvent = SessionEvent.model_validate(row["payload"])
    assert event.authorization_status == "invalid"
    record_activity(event=event)
    legacy: dict[str, Any] = event.model_dump(mode="json", exclude={"authorization_status"})
    legacy["event_id"] = str(uuid4())
    record_activity(event=SessionEvent.model_validate(legacy))
    entries = activity(station_id=station_id)
    assert len(entries) == 2
    assert {entry.authorization_status for entry in entries} == {"invalid", None}
