"""Verify local charging permissions and session transaction boundaries."""

import asyncio
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
import websockets
from fastapi import HTTPException
from websockets.typing import Subprotocol

from common.db import connect
from migrations.runner import migrate
from session_service.api import get_charging_tag, set_charging_tag
from session_service.models import ChargingTag, StartSession, StopSession
from session_service.service import create_session, start, stop
from tests.test_end_to_end import free_port, start_server, stop_server


def test_tag_state_and_session_transaction(isolated_database: str) -> None:
    """An authorized start serializes with disabling and remains stoppable afterward."""
    migrate(service="session")
    data: StartSession = StartSession(
        station_id=uuid4(),
        connector_id=1,
        started_at=datetime.now(UTC),
        meter_start_wh=100,
        id_tag="TEST",
    )
    rejected = start(data=data)
    assert rejected.authorization_status == "invalid"
    stop(
        transaction_id=rejected.transaction_id,
        data=StopSession(
            station_id=data.station_id, stopped_at=datetime.now(UTC), meter_stop_wh=101
        ),
    )
    set_charging_tag(data=ChargingTag(id_tag="TEST", active=True, expected_version=0))
    with ThreadPoolExecutor(max_workers=1) as executor:
        with connect() as conn:
            snapshot = create_session(conn=conn, data=data, operation_id=None)
            update = executor.submit(
                set_charging_tag, ChargingTag(id_tag="TEST", active=False, expected_version=1)
            )
            # The disable transaction cannot complete while the accepted start holds its lock.
            with pytest.raises(TimeoutError):
                update.result(timeout=0.2)
        assert update.result(timeout=5).active is False
    completed = stop(
        transaction_id=snapshot["transaction_id"],
        data=StopSession(
            station_id=data.station_id, stopped_at=datetime.now(UTC), meter_stop_wh=200
        ),
    )
    assert completed.state == "completed"
    with connect() as conn:
        row = conn.execute(query="SELECT count(*) AS n FROM charging_sessions").fetchone()
        assert row is not None and row["n"] == 2

    set_charging_tag(data=ChargingTag(id_tag="TEST", active=True, expected_version=2))
    operation_id = uuid4()
    accepted = start(data=data, operation_id=operation_id)
    set_charging_tag(data=ChargingTag(id_tag="TEST", active=False, expected_version=3))
    assert start(data=data, operation_id=operation_id) == accepted
    with pytest.raises(HTTPException) as stale:
        set_charging_tag(data=ChargingTag(id_tag="test", active=True, expected_version=3))
    assert stale.value.status_code == 409
    current = get_charging_tag(id_tag="test")
    assert current.version == 4 and not current.active


def test_ocpp_rejects_unknown_tag_then_accepts_active_tag(isolated_database: str) -> None:
    """Real OCPP calls receive Invalid before activation and Accepted afterward."""
    gateway_port: int = free_port()
    session_port: int = free_port()
    gateway_url: str = f"http://127.0.0.1:{gateway_port}"
    service: subprocess.Popen[bytes] = start_server(
        port=session_port, module="session_service.main:app"
    )
    gateway: subprocess.Popen[bytes] | None = None
    try:
        gateway = start_server(port=gateway_port, session_url=f"http://127.0.0.1:{session_port}")
        identity: str = f"auth-{uuid4().hex}"
        registration: httpx.Response = httpx.post(
            url=f"{gateway_url}/stations", json={"ocpp_identity": identity, "connectors": [1]}
        )
        assert registration.status_code == 201
        station_id: str = registration.json()["id"]

        async def exchange() -> None:
            """Exercise authorization over the wire without the simulator's assumptions."""
            async with websockets.connect(
                uri=f"ws://127.0.0.1:{gateway_port}/ocpp/{identity}",
                subprotocols=[Subprotocol("ocpp1.6")],
            ) as socket:
                await socket.send(
                    message=json.dumps(
                        [
                            2,
                            "boot",
                            "BootNotification",
                            {"chargePointVendor": "Test", "chargePointModel": "Test"},
                        ]
                    )
                )
                boot = json.loads(await socket.recv())
                assert boot[2]["status"] == "Accepted"
                await socket.send(
                    message=json.dumps([2, "authorize-invalid", "Authorize", {"idTag": "test"}])
                )
                invalid_authorization = json.loads(await socket.recv())
                assert invalid_authorization[2]["idTagInfo"]["status"] == "Invalid"
                assert httpx.get(url=f"{gateway_url}/stations/{station_id}/sessions").json() == []
                payload = {
                    "connectorId": 1,
                    "idTag": "test",
                    "meterStart": 100,
                    "timestamp": datetime.now(UTC).isoformat(),
                }
                await socket.send(message=json.dumps([2, "invalid", "StartTransaction", payload]))
                invalid = json.loads(await socket.recv())
                assert invalid[0] == 3 and invalid[2]["idTagInfo"]["status"] == "Invalid"
                assert invalid[2]["transactionId"] > 0
                invalid_session = httpx.get(
                    url=f"{gateway_url}/sessions/{invalid[2]['transactionId']}"
                ).json()
                assert invalid_session["authorization_status"] == "invalid"
                assert invalid_session["station_id"] == station_id
                await socket.send(
                    message=json.dumps(
                        [
                            2,
                            "invalid-stop",
                            "StopTransaction",
                            {
                                "transactionId": invalid[2]["transactionId"],
                                "idTag": "test",
                                "meterStop": 150,
                                "timestamp": datetime.now(UTC).isoformat(),
                            },
                        ]
                    )
                )
                invalid_stopped = json.loads(await socket.recv())
                assert invalid_stopped[:2] == [3, "invalid-stop"]
                assert "idTagInfo" not in invalid_stopped[2]
                activation = httpx.put(
                    url=f"{gateway_url}/charging-tags",
                    json={"id_tag": "TEST", "active": True, "expected_version": 0},
                )
                assert activation.status_code == 200
                await socket.send(
                    message=json.dumps([2, "authorize-valid", "Authorize", {"idTag": "test"}])
                )
                accepted_authorization = json.loads(await socket.recv())
                assert accepted_authorization[2]["idTagInfo"]["status"] == "Accepted"
                await socket.send(message=json.dumps([2, "accepted", "StartTransaction", payload]))
                accepted = json.loads(await socket.recv())
                assert accepted[0] == 3 and accepted[2]["idTagInfo"]["status"] == "Accepted"
                assert accepted[2]["transactionId"] > 0
                disabled = httpx.put(
                    url=f"{gateway_url}/charging-tags",
                    json={"id_tag": "TeSt", "active": False, "expected_version": 1},
                )
                assert disabled.status_code == 200
                stale = httpx.put(
                    url=f"{gateway_url}/charging-tags",
                    json={"id_tag": "TEST", "active": True, "expected_version": 1},
                )
                assert stale.status_code == 409
                state = httpx.get(url=f"{gateway_url}/charging-tags", params={"id_tag": "test"})
                assert state.status_code == 200
                assert state.json()["version"] == 2 and state.json()["active"] is False
                await socket.send(
                    message=json.dumps([2, "authorize-disabled", "Authorize", {"idTag": "test"}])
                )
                disabled_authorization = json.loads(await socket.recv())
                assert disabled_authorization[2]["idTagInfo"]["status"] == "Invalid"
                await socket.send(
                    message=json.dumps(
                        [
                            2,
                            "stop",
                            "StopTransaction",
                            {
                                "transactionId": accepted[2]["transactionId"],
                                "meterStop": 200,
                                "timestamp": datetime.now(UTC).isoformat(),
                            },
                        ]
                    )
                )
                stopped = json.loads(await socket.recv())
                assert stopped[0] == 3 and stopped[1] == "stop"
                assert "idTagInfo" not in stopped[2]
                await socket.send(message=json.dumps([2, "disabled", "StartTransaction", payload]))
                denied = json.loads(await socket.recv())
                assert denied[0] == 3 and denied[2]["idTagInfo"]["status"] == "Invalid"
                assert denied[2]["transactionId"] > 0

        asyncio.run(main=exchange())
    finally:
        if gateway is not None:
            stop_server(process=gateway)
        stop_server(process=service)
