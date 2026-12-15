"""Verify the simulator's pre-start and changed-decision behavior."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import pytest
import websockets
from websockets.legacy.server import WebSocketServerProtocol
from websockets.typing import Subprotocol

from app.simulator import run
from tests.test_end_to_end import free_port


@pytest.mark.parametrize("authorize_status", ["Invalid", "Accepted"])
def test_simulator_authorization_before_start(authorize_status: str) -> None:
    """A denied preflight sends no start; a later denial stops the reported transaction."""

    async def exercise() -> None:
        """Serve controlled OCPP responses to the actual simulator."""
        actions: list[str] = []
        stop_payload: dict[str, Any] = {}

        async def handler(socket: WebSocketServerProtocol) -> None:
            """Respond to requests and retain the stop sent after a changed decision."""
            async for raw in socket:
                message: list[Any] = json.loads(raw)
                action: str = message[2]
                actions.append(action)
                payload: dict[str, Any]
                if action == "BootNotification":
                    payload = {
                        "status": "Accepted",
                        "currentTime": datetime.now(UTC).isoformat(),
                        "interval": 300,
                    }
                elif action == "StatusNotification":
                    payload = {}
                elif action == "Authorize":
                    payload = {"idTagInfo": {"status": authorize_status}}
                elif action == "StartTransaction":
                    payload = {"idTagInfo": {"status": "Invalid"}, "transactionId": 123}
                elif action == "StopTransaction":
                    stop_payload.update(message[3])
                    payload = {}
                else:
                    raise AssertionError(f"unexpected action {action}")
                await socket.send(message=json.dumps([3, message[1], payload]))

        port: int = free_port()
        async with websockets.serve(
            ws_handler=handler, host="127.0.0.1", port=port, subprotocols=[Subprotocol("ocpp1.6")]
        ):
            with pytest.raises(RuntimeError, match="not authorized|deauthorized"):
                await run(
                    url=f"ws://127.0.0.1:{port}",
                    ocpp_identity="test",
                    connector=1,
                    hold=0,
                    session=True,
                )
        if authorize_status == "Invalid":
            assert actions == ["BootNotification", "StatusNotification", "Authorize"]
        else:
            assert actions == [
                "BootNotification",
                "StatusNotification",
                "Authorize",
                "StartTransaction",
                "StopTransaction",
            ]
            assert stop_payload["transactionId"] == 123
            assert stop_payload["meterStop"] == 10_000
            assert stop_payload["reason"] == "DeAuthorized"

    asyncio.run(main=exercise())
