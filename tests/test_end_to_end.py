"""Exercise the HTTP and OCPP boundaries against a real PostgreSQL database."""

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from typing import Any
from uuid import uuid4

import httpx
import websockets
from ocpp.v16 import ChargePoint, call
from websockets.exceptions import InvalidStatusCode
from websockets.typing import Subprotocol


def start_server(
    port: int, module: str = "app.main:app", session_url: str | None = None
) -> subprocess.Popen[bytes]:
    """Start an isolated API process and wait for it to serve requests."""
    process: subprocess.Popen[bytes] = subprocess.Popen(
        [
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
            httpx.get(f"http://127.0.0.1:{port}/docs", timeout=0.2)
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
    identity: str = f"test-{uuid4().hex}"
    process: subprocess.Popen[bytes] = start_server(port)
    try:
        response: httpx.Response = httpx.post(
            f"{base}/stations", json={"identity": identity, "connectors": [1]}
        )
        assert response.status_code == 201, response.text
        station_id: str = response.json()["id"]
        assert (
            httpx.post(
                f"{base}/stations", json={"identity": identity, "connectors": [1]}
            ).status_code
            == 409
        )
        for invalid in ([0], [1, 1], [2_147_483_648], [True]):
            assert (
                httpx.post(
                    f"{base}/stations", json={"identity": uuid4().hex, "connectors": invalid}
                ).status_code
                == 422
            )
        initial: dict[str, Any] = httpx.get(f"{base}/stations/{station_id}").json()
        assert initial["connection_state"] == "unknown"
        assert initial["connectors"][0]["status"] is None

        async def exchange() -> None:
            """Exercise rejection policies and the live charger exchange."""
            try:
                async with websockets.connect(
                    f"{ws}/unknown-{uuid4().hex}", subprotocols=[Subprotocol("ocpp1.6")]
                ):
                    raise AssertionError("unknown charger connected")
            except InvalidStatusCode as exc:
                assert exc.status_code == 403
            async with websockets.connect(
                f"{ws}/{identity}", subprotocols=[Subprotocol("ocpp1.6")]
            ) as connection:
                try:
                    async with websockets.connect(
                        f"{ws}/{identity}", subprotocols=[Subprotocol("ocpp1.6")]
                    ):
                        raise AssertionError("duplicate charger connected")
                except InvalidStatusCode as exc:
                    assert exc.status_code == 403
                await connection.send(
                    json.dumps(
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
                charger: ChargePoint = ChargePoint(identity, connection)
                reader: asyncio.Task[None] = asyncio.create_task(charger.start())
                try:
                    boot = await charger.call(
                        call.BootNotification(charge_point_vendor="Test", charge_point_model="Test")
                    )
                    assert boot.status == "Accepted"
                    await charger.call(
                        call.StatusNotification(
                            connector_id=1,
                            error_code="NoError",
                            status="Available",
                            timestamp="2026-01-01T12:00:00Z",
                        )
                    )
                    state: dict[str, Any] = httpx.get(f"{base}/stations/{station_id}").json()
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

        asyncio.run(exchange())
        state: dict[str, Any]
        for _ in range(50):
            state = httpx.get(f"{base}/stations/{station_id}").json()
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
                "--identity",
                identity,
                "--hold",
                "0",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        )
        assert "Connector status: Available" in simulator.stdout
        stop_server(process)
        process = start_server(port)
        state = httpx.get(f"{base}/stations/{station_id}").json()
        assert state["identity"] == identity
        assert state["connectors"][0]["status"] == "Available"
    finally:
        stop_server(process)


def free_port() -> int:
    """Ask the operating system for an available local port for a test server."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_session_across_gateway_and_service_restart() -> None:
    """Run the simulator, check the recorded energy and enforce session invariants."""
    from concurrent.futures import ThreadPoolExecutor

    gateway_port: int = free_port()
    session_port: int = free_port()
    session_url: str = f"http://127.0.0.1:{session_port}"
    gateway_url: str = f"http://127.0.0.1:{gateway_port}"
    service: subprocess.Popen[bytes] = start_server(session_port, "session_service.main:app")
    gateway: subprocess.Popen[bytes] | None = None
    try:
        gateway = start_server(gateway_port, session_url=session_url)
        identity: str = f"session-{uuid4().hex}"
        registration: httpx.Response = httpx.post(
            f"{gateway_url}/stations", json={"identity": identity, "connectors": [1, 2]}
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
                "--identity",
                identity,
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
        response: httpx.Response = httpx.get(f"{gateway_url}/sessions/{transaction_id}")
        assert response.status_code == 200, response.text
        session: dict[str, Any] = response.json()
        assert session["station_id"] == station_id
        assert session["state"] == "completed"
        assert session["meter_start_wh"] == 10_000
        assert session["meter_stop_wh"] == 13_500
        assert session["energy_wh"] == 3_500
        assert session["readings"][0]["energy_wh"] == 12_000
        history: httpx.Response = httpx.get(f"{gateway_url}/stations/{station_id}/sessions")
        assert history.status_code == 200
        assert history.json()[0]["transaction_id"] == transaction_id
        start_payload: dict[str, Any] = {
            "station_id": station_id,
            "connector_id": 2,
            "started_at": "2026-01-01T00:00:00Z",
            "meter_start_wh": 100,
        }
        with ThreadPoolExecutor(max_workers=2) as pool:
            results: list[httpx.Response] = list(
                pool.map(
                    lambda _: httpx.post(f"{session_url}/sessions", json=start_payload), range(2)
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
        assert httpx.post(readings_url, json=batch).status_code == 409
        assert httpx.get(f"{session_url}/sessions/{active_id}").json()["readings"] == []
        batch["readings"].pop()
        assert httpx.post(readings_url, json=batch).status_code == 200
        invalid_stop: httpx.Response = httpx.post(
            f"{session_url}/sessions/{active_id}/stop",
            json={
                "station_id": station_id,
                "stopped_at": "2026-01-01T00:02:00Z",
                "meter_stop_wh": 149,
            },
        )
        assert invalid_stop.status_code == 409
        stop_server(service)
        service = start_server(session_port, "session_service.main:app")
        persisted: httpx.Response = httpx.get(f"{gateway_url}/sessions/{transaction_id}")
        assert persisted.status_code == 200
        assert persisted.json()["energy_wh"] == 3_500
        assert httpx.get(f"{session_url}/sessions/{active_id}").json()["state"] == "active"
    finally:
        if gateway is not None:
            stop_server(gateway)
        stop_server(service)
