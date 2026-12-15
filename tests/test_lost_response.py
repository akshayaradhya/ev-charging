"""Exercise investigation after a committed OCPP start response is lost."""

import asyncio
import json
import subprocess
import time
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import websockets
from websockets.exceptions import ConnectionClosed
from websockets.legacy.server import WebSocketServerProtocol
from websockets.typing import Subprotocol

from app.simulator import reconnect
from tests.test_end_to_end import free_port, start_server, stop_server


def test_investigate_lost_start_response(isolated_database: str) -> None:
    """A committed start is discoverable, but a repeated start cannot prove identity."""
    gateway_port: int = free_port()
    session_port: int = free_port()
    proxy_port: int = free_port()
    base: str = f"http://127.0.0.1:{gateway_port}"
    identity: str = f"lost-{uuid4().hex}"
    gateway_url: str = f"ws://127.0.0.1:{gateway_port}/ocpp/{identity}"
    session_service: subprocess.Popen[bytes] = start_server(
        port=session_port, module="session_service.main:app"
    )
    gateway: subprocess.Popen[bytes] | None = None
    try:
        gateway = start_server(port=gateway_port, session_url=f"http://127.0.0.1:{session_port}")
        registered: httpx.Response = httpx.post(
            url=f"{base}/stations", json={"ocpp_identity": identity, "connectors": [1]}
        )
        assert registered.status_code == 201
        station_id: str = registered.json()["id"]
        start: dict[str, Any] = {
            "connectorId": 1,
            "idTag": "DEMO",
            "meterStart": 10000,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        dropped: list[list[Any]] = []

        async def lose_response(charger: WebSocketServerProtocol) -> None:
            """Forward calls until a successful start response, then drop it and disconnect."""
            async with websockets.connect(
                uri=gateway_url, subprotocols=[Subprotocol("ocpp1.6")]
            ) as upstream:
                async for message in charger:
                    call: list[Any] = json.loads(message)
                    await upstream.send(message=message)
                    response: list[Any] = json.loads(
                        await asyncio.wait_for(fut=upstream.recv(), timeout=10)
                    )
                    if call[2] == "StartTransaction" and response[0] == 3:
                        dropped.append(response)
                        await charger.close()
                        return
                    await charger.send(message=json.dumps(response))

        async def exchange_lost_start() -> None:
            """Show that the simulated charger never receives the committed response."""
            async with websockets.serve(
                ws_handler=lose_response,
                host="127.0.0.1",
                port=proxy_port,
                subprotocols=[Subprotocol("ocpp1.6")],
            ):
                async with websockets.connect(
                    uri=f"ws://127.0.0.1:{proxy_port}", subprotocols=[Subprotocol("ocpp1.6")]
                ) as socket:
                    await socket.send(
                        message=json.dumps(
                            [
                                2,
                                "boot",
                                "BootNotification",
                                {"chargePointVendor": "Demo", "chargePointModel": "Simulator"},
                            ]
                        )
                    )
                    assert json.loads(await socket.recv())[2]["status"] == "Accepted"
                    await socket.send(message=json.dumps([2, "start", "StartTransaction", start]))
                    try:
                        await socket.recv()
                    except ConnectionClosed:
                        pass
                    else:
                        raise AssertionError("charger unexpectedly received the start response")

        asyncio.run(main=asyncio.wait_for(fut=exchange_lost_start(), timeout=20))
        assert len(dropped) == 1 and dropped[0][2]["idTagInfo"]["status"] == "Accepted"
        history: httpx.Response = httpx.get(
            url=f"{base}/stations/{station_id}/sessions", params={"state": "active"}
        )
        assert history.status_code == 200
        sessions: list[dict[str, Any]] = history.json()
        assert len(sessions) == 1
        candidate: dict[str, Any] = sessions[0]
        assert candidate["transaction_id"] == dropped[0][2]["transactionId"]
        assert candidate["connector_id"] == 1 and candidate["meter_start_wh"] == 10000
        assert candidate["state"] == "active" and candidate["stopped_at"] is None
        assert datetime.fromisoformat(candidate["started_at"]) == datetime.fromisoformat(
            start["timestamp"]
        )
        deadline: float = time.monotonic() + 5
        while time.monotonic() < deadline:
            station: dict[str, Any] = httpx.get(url=f"{base}/stations/{station_id}").json()
            if station["connection_state"] == "disconnected":
                break
            time.sleep(0.05)
        assert station["connection_state"] == "disconnected"

        async def retry_start() -> list[Any]:
            """Retrying on a new connection cannot recover the original response."""
            async with reconnect(
                url=f"ws://127.0.0.1:{gateway_port}/ocpp", ocpp_identity=identity
            ) as socket:
                await socket.send(
                    message=json.dumps(
                        [
                            2,
                            "boot-again",
                            "BootNotification",
                            {"chargePointVendor": "Demo", "chargePointModel": "Simulator"},
                        ]
                    )
                )
                assert json.loads(await socket.recv())[2]["status"] == "Accepted"
                await socket.send(message=json.dumps([2, "retry", "StartTransaction", start]))
                response: list[Any] = json.loads(await socket.recv())
                return response

        retry: list[Any] = asyncio.run(main=asyncio.wait_for(fut=retry_start(), timeout=20))
        assert retry[:3] == [4, "retry", "PropertyConstraintViolation"]
        after: httpx.Response = httpx.get(
            url=f"{base}/stations/{station_id}/sessions", params={"state": "active"}
        )
        assert after.status_code == 200 and len(after.json()) == 1
        assert after.json()[0]["transaction_id"] == candidate["transaction_id"]
    finally:
        if gateway is not None:
            stop_server(process=gateway)
        stop_server(process=session_service)
