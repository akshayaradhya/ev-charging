"""Exercise the HTTP and OCPP boundaries against a real PostgreSQL database."""

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any
from uuid import uuid4

import httpx
import pytest
import websockets
from ocpp.v16 import ChargePoint, call, call_result
from psycopg.types.json import Jsonb
from websockets.datastructures import Headers
from websockets.exceptions import InvalidStatusCode
from websockets.legacy.server import HTTPResponse, WebSocketServerProtocol
from websockets.typing import Subprotocol

from app.simulator import reconnect
from common.db import connect


def start_server(
    port: int, module: str = "app.main:app", session_url: str | None = None
) -> subprocess.Popen[bytes]:
    """Start an isolated API process and wait for it to serve requests."""
    process: subprocess.Popen[bytes] = subprocess.Popen(
        args=[
            sys.executable,
            "-m",
            "uvicorn",
            module,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        env={**os.environ, **({"SESSION_SERVICE_URL": session_url} if session_url else {})},
    )
    for _ in range(100):
        if process.poll() is not None:
            raise RuntimeError("server failed to start")
        try:
            httpx.get(url=f"http://127.0.0.1:{port}/docs", timeout=0.2)
            if module == "session_service.main:app":
                response: httpx.Response = httpx.get(
                    url=f"http://127.0.0.1:{port}/charging-tags", params={"id_tag": "DEMO"}
                )
                if response.status_code == 404:
                    response = httpx.put(
                        url=f"http://127.0.0.1:{port}/charging-tags",
                        json={"id_tag": "DEMO", "active": True, "expected_version": 0},
                    )
                response.raise_for_status()
            return process
        except httpx.TransportError:
            time.sleep(0.1)
    process.terminate()
    process.wait()
    raise RuntimeError("server startup timed out")


def stop_server(process: subprocess.Popen[bytes]) -> None:
    """Terminate the test server and wait for its cleanup to finish."""
    process.terminate()
    process.wait(timeout=10)


def test_registered_charger_and_restart() -> None:
    """Verify registration, protocol exchange, disconnect, and persistence."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    base: str = f"http://127.0.0.1:{port}"
    ws: str = f"ws://127.0.0.1:{port}/ocpp"
    ocpp_identity: str = f"test-{uuid4().hex}"
    process: subprocess.Popen[bytes] = start_server(port=port)
    try:
        response: httpx.Response = httpx.post(
            url=f"{base}/stations", json={"ocpp_identity": ocpp_identity, "connectors": [1]}
        )
        assert response.status_code == 201, response.text
        station_id: str = response.json()["id"]
        assert (
            httpx.post(
                url=f"{base}/stations", json={"ocpp_identity": ocpp_identity, "connectors": [1]}
            ).status_code
            == 409
        )
        for invalid in ([0], [1, 1], [2_147_483_648], [True]):
            assert (
                httpx.post(
                    url=f"{base}/stations",
                    json={"ocpp_identity": uuid4().hex, "connectors": invalid},
                ).status_code
                == 422
            )
        initial: dict[str, Any] = httpx.get(url=f"{base}/stations/{station_id}").json()
        assert initial["connection_state"] == "unknown"
        assert initial["connectors"][0]["status"] is None

        async def exchange() -> None:
            """Exercise rejection policies and the live charger exchange."""
            try:
                async with websockets.connect(
                    uri=f"{ws}/unknown-{uuid4().hex}", subprotocols=[Subprotocol("ocpp1.6")]
                ):
                    raise AssertionError("unknown charger connected")
            except InvalidStatusCode as exc:
                assert exc.status_code == 403
            async with websockets.connect(
                uri=f"{ws}/{ocpp_identity}", subprotocols=[Subprotocol("ocpp1.6")]
            ) as connection:
                try:
                    async with websockets.connect(
                        uri=f"{ws}/{ocpp_identity}", subprotocols=[Subprotocol("ocpp1.6")]
                    ):
                        raise AssertionError("duplicate charger connected")
                except InvalidStatusCode as exc:
                    assert exc.status_code == 403
                await connection.send(
                    message=json.dumps(
                        [
                            2,
                            "before-boot",
                            "StatusNotification",
                            {"connectorId": 1, "errorCode": "NoError", "status": "Available"},
                        ]
                    )
                )
                assert json.loads(await connection.recv())[0:3] == [
                    4,
                    "before-boot",
                    "SecurityError",
                ]
                # Both device metadata fields are required by the OCPP boot schema.
                for missing_field, payload in (
                    ("model", {"chargePointVendor": "Test"}),
                    ("vendor", {"chargePointModel": "Test"}),
                ):
                    await connection.send(
                        message=json.dumps([2, missing_field, "BootNotification", payload])
                    )
                    assert json.loads(await connection.recv())[0:2] == [4, missing_field]
                charger: ChargePoint = ChargePoint(id=ocpp_identity, connection=connection)
                reader: asyncio.Task[None] = asyncio.create_task(coro=charger.start())
                try:
                    boot: Any = await charger.call(
                        payload=call.BootNotification(
                            charge_point_vendor="Test", charge_point_model="Test"
                        )
                    )
                    assert boot.status == "Accepted"
                    await charger.call(
                        payload=call.StatusNotification(
                            connector_id=1,
                            error_code="NoError",
                            status="Available",
                            timestamp="2026-01-01T12:00:00Z",
                        )
                    )
                    state: dict[str, Any] = httpx.get(url=f"{base}/stations/{station_id}").json()
                    assert state["connection_state"] == "connected"
                    assert state["boot_at"]
                    assert state["connectors"][0]["status"] == "Available"
                    assert state["connectors"][0]["device_timestamp"].startswith(
                        "2026-01-01T12:00:00"
                    )
                    assert state["connectors"][0]["received_at"]
                finally:
                    reader.cancel()
                    await asyncio.gather(reader, return_exceptions=True)

        asyncio.run(main=exchange())
        state: dict[str, Any]
        for _ in range(50):
            state = httpx.get(url=f"{base}/stations/{station_id}").json()
            if state["connection_state"] == "disconnected":
                break
            time.sleep(0.1)
        assert state["connection_state"] == "disconnected"
        # Exercise the actual CLI simulator as well as the protocol test client.
        simulator: subprocess.CompletedProcess[str] = subprocess.run(
            [
                sys.executable,
                "-m",
                "app.simulator",
                "--url",
                ws,
                "--ocpp-identity",
                ocpp_identity,
                "--hold",
                "0",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        )
        assert "Connector status: Available" in simulator.stdout
        stop_server(process=process)
        process = start_server(port=port)
        state = httpx.get(url=f"{base}/stations/{station_id}").json()
        assert state["ocpp_identity"] == ocpp_identity
        assert state["connectors"][0]["status"] == "Available"
    finally:
        stop_server(process=process)


def free_port() -> int:
    """Ask the operating system for an available local port for a test server."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_reconnect_retries_only_rejected_handshakes() -> None:
    """A delayed release is retried, with a bound and no retry for other errors."""

    async def exercise() -> None:
        """Use a real WebSocket server to reject selected handshake attempts."""
        count: int = 0
        rejected_status: HTTPStatus = HTTPStatus.FORBIDDEN
        reject_until: int = 2

        async def process_request(path: str, headers: Headers) -> HTTPResponse | None:
            """Reject attempts until the simulated previous connection is released."""
            nonlocal count
            count += 1
            if count <= reject_until:
                return rejected_status, [], b"not ready"
            return None

        async def handler(socket: WebSocketServerProtocol) -> None:
            """Keep the accepted socket open until the client closes it."""
            await socket.wait_closed()

        port: int = free_port()
        async with websockets.serve(
            ws_handler=handler, host="127.0.0.1", port=port, process_request=process_request
        ):
            async with reconnect(
                url=f"ws://127.0.0.1:{port}", ocpp_identity="demo", attempts=3, delay=0.01
            ):
                assert count == 3
            count = 0
            reject_until = 10
            with pytest.raises(InvalidStatusCode) as error:
                async with reconnect(
                    url=f"ws://127.0.0.1:{port}", ocpp_identity="demo", attempts=2, delay=0.01
                ):
                    pytest.fail("a rejected connection was accepted")
            assert error.value.status_code == 403
            assert count == 2
            count = 0
            rejected_status = HTTPStatus.INTERNAL_SERVER_ERROR
            with pytest.raises(InvalidStatusCode) as error:
                async with reconnect(
                    url=f"ws://127.0.0.1:{port}", ocpp_identity="demo", attempts=3, delay=0.01
                ):
                    pytest.fail("a failed connection was accepted")
            assert error.value.status_code == 500
            assert count == 1

    asyncio.run(main=exercise())


def test_offline_reading_and_stop_are_reported_after_reconnect(isolated_database: str) -> None:
    """A known transaction stays active offline and completes after delayed reports."""
    gateway_port: int = free_port()
    session_port: int = free_port()
    gateway_url: str = f"http://127.0.0.1:{gateway_port}"
    session_url: str = f"http://127.0.0.1:{session_port}"
    service: subprocess.Popen[bytes] = start_server(
        port=session_port, module="session_service.main:app"
    )
    gateway: subprocess.Popen[bytes] | None = None
    simulator: subprocess.Popen[str] | None = None
    try:
        gateway = start_server(port=gateway_port, session_url=session_url)
        identity: str = f"offline-{uuid4().hex}"
        registration: httpx.Response = httpx.post(
            url=f"{gateway_url}/stations", json={"ocpp_identity": identity, "connectors": [1]}
        )
        assert registration.status_code == 201, registration.text
        station_id: str = registration.json()["id"]
        simulator = subprocess.Popen(
            args=[
                sys.executable,
                "-m",
                "app.simulator",
                "--url",
                f"ws://127.0.0.1:{gateway_port}/ocpp",
                "--ocpp-identity",
                identity,
                "--session",
                "--reconnect-after-offline",
                "--offline-seconds",
                "8",
                "--hold",
                "0",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline: float = time.monotonic() + 15
        transaction_id: int | None = None
        while time.monotonic() < deadline:
            assert simulator.poll() is None, "simulator exited before offline state was observed"
            station: dict[str, Any] = httpx.get(url=f"{gateway_url}/stations/{station_id}").json()
            sessions: list[dict[str, Any]] = httpx.get(
                url=f"{gateway_url}/stations/{station_id}/sessions", params={"state": "active"}
            ).json()
            if station["connection_state"] == "disconnected" and sessions:
                transaction_id = sessions[0]["transaction_id"]
                assert sessions[0]["state"] == "active"
                assert sessions[0]["readings"] == []
                break
            time.sleep(0.1)
        assert transaction_id is not None, "did not observe the active offline session"
        stdout: str
        stderr: str
        stdout, stderr = simulator.communicate(timeout=20)
        assert simulator.returncode == 0, stderr
        assert f"Offline transaction: {transaction_id}; readings buffered" in stdout
        assert f"Completed transaction: {transaction_id}" in stdout
        completed: dict[str, Any] = httpx.get(url=f"{gateway_url}/sessions/{transaction_id}").json()
        assert completed["state"] == "completed"
        assert completed["energy_wh"] == 3500
        assert [reading["energy_wh"] for reading in completed["readings"]] == [12000]
        start: datetime = datetime.fromisoformat(completed["started_at"])
        observed: datetime = datetime.fromisoformat(completed["readings"][0]["observed_at"])
        stop: datetime = datetime.fromisoformat(completed["stopped_at"])
        received: datetime = datetime.fromisoformat(completed["readings"][0]["received_at"])
        assert (observed - start).total_seconds() >= 3
        assert (stop - observed).total_seconds() >= 3
        assert observed < received
    finally:
        if simulator is not None and simulator.poll() is None:
            simulator.kill()
            simulator.communicate(timeout=10)
        if gateway is not None:
            stop_server(process=gateway)
        stop_server(process=service)


def test_multiple_ocpp_readings_are_available_in_session(isolated_database: str) -> None:
    """Expose each accepted OCPP reading and its timestamps through the gateway."""
    gateway_port: int = free_port()
    session_port: int = free_port()
    gateway_url: str = f"http://127.0.0.1:{gateway_port}"
    session_url: str = f"http://127.0.0.1:{session_port}"
    identity: str = f"readings-{uuid4().hex}"
    service: subprocess.Popen[bytes] = start_server(
        port=session_port, module="session_service.main:app"
    )
    gateway: subprocess.Popen[bytes] | None = None
    try:
        gateway = start_server(port=gateway_port, session_url=session_url)
        registration: httpx.Response = httpx.post(
            url=f"{gateway_url}/stations", json={"ocpp_identity": identity, "connectors": [1]}
        )
        assert registration.status_code == 201, registration.text
        station_id: str = registration.json()["id"]

        async def exchange() -> None:
            """Send three readings while keeping the charger connected."""
            async with websockets.connect(
                uri=f"ws://127.0.0.1:{gateway_port}/ocpp/{identity}",
                subprotocols=[Subprotocol("ocpp1.6")],
            ) as connection:
                charger: ChargePoint = ChargePoint(id=identity, connection=connection)
                reader: asyncio.Task[None] = asyncio.create_task(coro=charger.start())
                try:
                    boot: object = await charger.call(
                        payload=call.BootNotification(
                            charge_point_vendor="Test", charge_point_model="Test"
                        ),
                        suppress=False,
                    )
                    assert isinstance(boot, call_result.BootNotification)
                    assert boot.status == "Accepted"
                    start: object = await charger.call(
                        payload=call.StartTransaction(
                            connector_id=1,
                            id_tag="DEMO",
                            meter_start=10_000,
                            timestamp="2026-01-01T00:00:00Z",
                        ),
                        suppress=False,
                    )
                    assert isinstance(start, call_result.StartTransaction)
                    assert start.id_tag_info["status"] == "Accepted"
                    expected: list[tuple[str, int]] = [
                        ("2026-01-01T00:00:01Z", 10_005),
                        ("2026-01-01T00:00:02Z", 10_010),
                        ("2026-01-01T00:00:03Z", 10_015),
                    ]
                    receipt_windows: list[tuple[datetime, datetime]] = []
                    for observed_at, energy_wh in expected:
                        before: datetime = datetime.now(UTC)
                        result: object = await charger.call(
                            payload=call.MeterValues(
                                connector_id=1,
                                transaction_id=start.transaction_id,
                                meter_value=[
                                    {
                                        "timestamp": observed_at,
                                        "sampled_value": [
                                            {
                                                "value": str(energy_wh),
                                                "measurand": "Energy.Active.Import.Register",
                                                "unit": "Wh",
                                            }
                                        ],
                                    }
                                ],
                            ),
                            suppress=False,
                        )
                        after: datetime = datetime.now(UTC)
                        assert isinstance(result, call_result.MeterValues)
                        receipt_windows.append((before, after))

                    response: httpx.Response = httpx.get(
                        url=f"{gateway_url}/sessions/{start.transaction_id}"
                    )
                    assert response.status_code == 200, response.text
                    session: dict[str, Any] = response.json()
                    assert session["station_id"] == station_id
                    assert session["connector_id"] == 1
                    assert session["state"] == "active"
                    assert session["stopped_at"] is None
                    readings: list[dict[str, Any]] = session["readings"]
                    assert len(readings) == len(expected)
                    for reading, (observed_at, energy_wh), (before, after) in zip(
                        readings, expected, receipt_windows, strict=True
                    ):
                        assert reading["energy_wh"] == energy_wh
                        assert datetime.fromisoformat(reading["observed_at"]) == (
                            datetime.fromisoformat(observed_at)
                        )
                        received_at: datetime = datetime.fromisoformat(reading["received_at"])
                        assert received_at.utcoffset() is not None
                        assert before <= received_at <= after
                finally:
                    reader.cancel()
                    await asyncio.gather(reader, return_exceptions=True)

        asyncio.run(main=exchange())
    finally:
        if gateway is not None:
            stop_server(process=gateway)
        stop_server(process=service)


def test_session_across_gateway_and_service_restart(isolated_database: str) -> None:
    """Run the simulator, check the recorded energy and enforce session invariants."""
    from concurrent.futures import ThreadPoolExecutor

    gateway_port: int = free_port()
    session_port: int = free_port()
    session_url: str = f"http://127.0.0.1:{session_port}"
    gateway_url: str = f"http://127.0.0.1:{gateway_port}"
    service: subprocess.Popen[bytes] = start_server(
        port=session_port, module="session_service.main:app"
    )
    gateway: subprocess.Popen[bytes] | None = None
    try:
        gateway = start_server(port=gateway_port, session_url=session_url)
        ocpp_identity: str = f"session-{uuid4().hex}"
        registration: httpx.Response = httpx.post(
            url=f"{gateway_url}/stations",
            json={"ocpp_identity": ocpp_identity, "connectors": [1, 2]},
        )
        assert registration.status_code == 201, registration.text
        station_id: str = registration.json()["id"]
        result: subprocess.CompletedProcess[str] = subprocess.run(
            [
                sys.executable,
                "-m",
                "app.simulator",
                "--url",
                f"ws://127.0.0.1:{gateway_port}/ocpp",
                "--ocpp-identity",
                ocpp_identity,
                "--hold",
                "0",
                "--session",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        transaction_id: int = int(result.stdout.split("Completed transaction: ")[1].splitlines()[0])
        response: httpx.Response = httpx.get(url=f"{gateway_url}/sessions/{transaction_id}")
        assert response.status_code == 200, response.text
        session: dict[str, Any] = response.json()
        assert session["station_id"] == station_id
        assert session["state"] == "completed"
        assert session["meter_start_wh"] == 10_000
        assert session["meter_stop_wh"] == 13_500
        assert session["energy_wh"] == 3_500
        assert session["readings"][0]["energy_wh"] == 12_000
        history: httpx.Response = httpx.get(url=f"{gateway_url}/stations/{station_id}/sessions")
        assert history.status_code == 200
        assert history.json()[0]["transaction_id"] == transaction_id
        start_payload: dict[str, Any] = {
            "station_id": station_id,
            "connector_id": 2,
            "started_at": "2026-01-01T00:00:00Z",
            "meter_start_wh": 100,
            "id_tag": "DEMO",
        }
        with ThreadPoolExecutor(max_workers=2) as pool:
            results: list[httpx.Response] = list(
                pool.map(
                    lambda _: httpx.post(url=f"{session_url}/sessions", json=start_payload),
                    range(2),
                )
            )
        assert sorted(item.status_code for item in results) == [201, 409]
        active_id: int = next(
            item.json()["transaction_id"] for item in results if item.status_code == 201
        )
        readings_url: str = f"{session_url}/sessions/{active_id}/readings"
        batch: dict[str, Any] = {
            "station_id": station_id,
            "connector_id": 2,
            "readings": [
                {"observed_at": "2026-01-01T00:01:00Z", "energy_wh": 150},
                {"observed_at": "2026-01-01T00:02:00Z", "energy_wh": 120},
            ],
        }
        assert httpx.post(url=readings_url, json=batch).status_code == 409
        assert httpx.get(url=f"{session_url}/sessions/{active_id}").json()["readings"] == []
        batch["readings"].pop()
        assert httpx.post(url=readings_url, json=batch).status_code == 200
        invalid_stop: httpx.Response = httpx.post(
            url=f"{session_url}/sessions/{active_id}/stop",
            json={
                "station_id": station_id,
                "stopped_at": "2026-01-01T00:02:00Z",
                "meter_stop_wh": 149,
            },
        )
        assert invalid_stop.status_code == 409
        stop_server(process=service)
        service = start_server(port=session_port, module="session_service.main:app")
        persisted: httpx.Response = httpx.get(url=f"{gateway_url}/sessions/{transaction_id}")
        assert persisted.status_code == 200
        assert persisted.json()["energy_wh"] == 3_500
        assert httpx.get(url=f"{session_url}/sessions/{active_id}").json()["state"] == "active"
    finally:
        if gateway is not None:
            stop_server(process=gateway)
        stop_server(process=service)


def start_disconnect_proxy(port: int, upstream: str) -> subprocess.Popen[bytes]:
    """Start the TCP fault proxy and wait until its local status endpoint responds."""
    process: subprocess.Popen[bytes] = subprocess.Popen(
        args=[sys.executable, "-m", "tests.disconnect_proxy", str(port), upstream]
    )
    for _ in range(100):
        if process.poll() is not None:
            raise RuntimeError("disconnect proxy failed to start")
        try:
            httpx.get(url=f"http://127.0.0.1:{port}/_faults", timeout=0.2).raise_for_status()
            return process
        except httpx.TransportError:
            time.sleep(0.1)
    stop_server(process=process)
    raise RuntimeError("disconnect proxy startup timed out")


@pytest.mark.parametrize(argnames="failure_mode", argvalues=["http_503", "disconnect"])
def test_internal_replay_and_post_commit_failure(failure_mode: str, isolated_database: str) -> None:
    """Recover from a 503 or dropped connection after a session service commit."""
    from concurrent.futures import ThreadPoolExecutor

    session_port: int = free_port()
    proxy_port: int = free_port()
    gateway_port: int = free_port()
    session_url: str = f"http://127.0.0.1:{session_port}"
    proxy_url: str = f"http://127.0.0.1:{proxy_port}"
    gateway_url: str = f"http://127.0.0.1:{gateway_port}"
    service: subprocess.Popen[bytes] = start_server(
        port=session_port, module="session_service.main:app"
    )
    proxy: subprocess.Popen[bytes] | None = None
    gateway: subprocess.Popen[bytes] | None = None
    try:
        if failure_mode == "disconnect":
            proxy = start_disconnect_proxy(port=proxy_port, upstream=session_url)
        else:
            proxy = start_server(
                port=proxy_port, module="tests.fault_proxy:app", session_url=session_url
            )
        gateway = start_server(port=gateway_port, session_url=proxy_url)
        ocpp_identity: str = f"retry-{uuid4().hex}"
        registration: httpx.Response = httpx.post(
            url=f"{gateway_url}/stations",
            json={"ocpp_identity": ocpp_identity, "connectors": [1, 2]},
        )
        assert registration.status_code == 201
        station_id: str = registration.json()["id"]
        result: subprocess.CompletedProcess[str] = subprocess.run(
            [
                sys.executable,
                "-m",
                "app.simulator",
                "--url",
                f"ws://127.0.0.1:{gateway_port}/ocpp",
                "--ocpp-identity",
                ocpp_identity,
                "--hold",
                "0",
                "--session",
            ],
            capture_output=True,
            text=True,
            timeout=45,
        )
        assert result.returncode == 0, result.stderr
        transaction_id: int = int(result.stdout.split("Completed transaction: ")[1].splitlines()[0])
        sessions: list[dict[str, Any]] = httpx.get(
            url=f"{session_url}/stations/{station_id}/sessions"
        ).json()
        assert len(sessions) == 1
        assert sessions[0]["transaction_id"] == transaction_id
        assert sessions[0]["energy_wh"] == 3500
        assert len(sessions[0]["readings"]) == 1
        faults: dict[str, Any] = httpx.get(url=f"{proxy_url}/_faults").json()
        attempts: dict[str, int] = faults["attempts"] if failure_mode == "disconnect" else faults
        if failure_mode == "disconnect":
            assert faults["disconnects"] == 3
        assert len(attempts) == 3 and set(attempts.values()) == {2}

        operation_id: str = str(uuid4())
        headers: dict[str, str] = {"Idempotency-Key": operation_id}
        payload: dict[str, Any] = {
            "station_id": station_id,
            "connector_id": 2,
            "started_at": "2026-01-01T00:00:00Z",
            "meter_start_wh": 100,
            "id_tag": "DEMO",
        }
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses: list[httpx.Response] = list(
                pool.map(
                    lambda _: httpx.post(
                        url=f"{session_url}/sessions", json=payload, headers=headers
                    ),
                    range(2),
                )
            )
        assert [response.status_code for response in responses] == [201, 201]
        assert responses[0].json() == responses[1].json()
        changed: dict[str, Any] = {**payload, "meter_start_wh": 101}
        assert (
            httpx.post(url=f"{session_url}/sessions", json=changed, headers=headers).status_code
            == 409
        )
        active_id: int = responses[0].json()["transaction_id"]
        reading_headers: dict[str, str] = {"Idempotency-Key": str(uuid4())}
        first_batch: dict[str, Any] = {
            "station_id": station_id,
            "connector_id": 2,
            "readings": [{"observed_at": "2026-01-01T00:00:10Z", "energy_wh": 150}],
        }
        readings_url: str = f"{session_url}/sessions/{active_id}/readings"
        original_reading: httpx.Response = httpx.post(
            url=readings_url, json=first_batch, headers=reading_headers
        )
        assert original_reading.status_code == 200
        next_batch: dict[str, Any] = {
            **first_batch,
            "readings": [{"observed_at": "2026-01-01T00:00:20Z", "energy_wh": 175}],
        }
        next_headers: dict[str, str] = {"Idempotency-Key": str(uuid4())}
        assert (
            httpx.post(url=readings_url, json=next_batch, headers=next_headers).status_code == 200
        )
        historical: httpx.Response = httpx.post(
            url=readings_url, json=first_batch, headers=reading_headers
        )
        assert historical.status_code == 200 and historical.json() == original_reading.json()
        assert len(historical.json()["readings"]) == 1
        with connect() as conn:
            snapshots: list[dict[str, Any]] = conn.execute(
                query="SELECT response FROM session_operations WHERE operation_id IN (%s, %s)",
                params=(reading_headers["Idempotency-Key"], next_headers["Idempotency-Key"]),
            ).fetchall()
            assert len(snapshots) == 2
            assert all(item["response"]["snapshot_version"] == 1 for item in snapshots)
            assert all("readings" not in item["response"]["session"] for item in snapshots)
        stop_headers: dict[str, str] = {"Idempotency-Key": str(uuid4())}
        stop_payload: dict[str, Any] = {
            "station_id": station_id,
            "stopped_at": "2026-01-01T00:01:00Z",
            "meter_stop_wh": 200,
        }
        rejected: httpx.Response = httpx.post(
            url=f"{session_url}/sessions/{active_id}/stop",
            json={**stop_payload, "meter_stop_wh": 99},
            headers=stop_headers,
        )
        assert rejected.status_code == 409
        # A failed mutation must not reserve the key or persist its partial result.
        first: httpx.Response = httpx.post(
            url=f"{session_url}/sessions/{active_id}/stop", json=stop_payload, headers=stop_headers
        )
        assert first.status_code == 200
        second: httpx.Response = httpx.post(
            url=f"{session_url}/sessions/{active_id}/stop", json=stop_payload, headers=stop_headers
        )
        assert second.status_code == 200 and first.json() == second.json()
        old_start: httpx.Response = httpx.post(
            url=f"{session_url}/sessions", json=payload, headers=headers
        )
        assert old_start.status_code == 201 and old_start.json() == responses[0].json()
        assert old_start.json()["state"] == "active"
        assert httpx.get(url=f"{session_url}/sessions/{active_id}").json()["state"] == "completed"
        # The request ID also binds the operation and target, not just the payload.
        assert (
            httpx.post(
                url=f"{session_url}/sessions/{active_id}/stop", json=stop_payload, headers=headers
            ).status_code
            == 409
        )
        # Pre-fix rows contain full responses; they must remain replayable after upgrade.
        with connect() as conn:
            conn.execute(
                query="UPDATE session_operations SET response = %s WHERE operation_id = %s",
                params=(Jsonb(obj=first.json()), stop_headers["Idempotency-Key"]),
            )
        stop_server(process=service)
        service = start_server(port=session_port, module="session_service.main:app")
        replay: httpx.Response = httpx.post(
            url=f"{session_url}/sessions/{active_id}/stop", json=stop_payload, headers=stop_headers
        )
        assert replay.status_code == 200 and replay.json() == first.json()
    finally:
        if gateway is not None:
            stop_server(process=gateway)
        if proxy is not None:
            stop_server(process=proxy)
        stop_server(process=service)
