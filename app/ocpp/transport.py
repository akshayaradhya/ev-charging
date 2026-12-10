"""Accept charger WebSockets and record their connection observations."""

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

from app.ocpp.charger import Charger, SocketAdapter
from app.stations.repository import record_connection, station_exists

router: APIRouter = APIRouter()

# Safe only with one event loop and one process; see docs/first-slice.md.
connections: set[str] = set()


@router.websocket("/ocpp/{identity}")
async def ocpp(socket: WebSocket, identity: str) -> None:
    """Accept one registered local charger and record its connection lifecycle."""
    if "ocpp1.6" not in socket.scope.get("subprotocols", []):
        await socket.close(code=1008)
        return
    known: bool = await run_in_threadpool(station_exists, identity)
    if not known or identity in connections:
        await socket.close(code=1008)
        return
    # No await between the check and reservation: this is atomic in one event loop.
    connections.add(identity)
    accepted: bool = False
    try:
        await socket.accept(subprotocol="ocpp1.6")
        accepted = True
        await run_in_threadpool(record_connection, identity, "connected")
        charger: Charger = Charger(identity, SocketAdapter(socket))
        await charger.start()
    except WebSocketDisconnect:
        pass
    finally:
        try:
            if accepted:
                await run_in_threadpool(record_connection, identity, "disconnected")
        finally:
            connections.discard(identity)
