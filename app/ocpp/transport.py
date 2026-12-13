"""Accept charger WebSockets and record their connection observations."""

import logging
from uuid import UUID

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

from app.ocpp.charger import Charger, SocketAdapter
from app.stations.repository import record_connection, resolve_station
from common.logging import log_event

logger: logging.Logger = logging.getLogger("ev.gateway")
router: APIRouter = APIRouter()

# Safe only with one event loop and one process; see docs/first-slice.md.
connections: set[str] = set()


@router.websocket(path="/ocpp/{ocpp_identity}")
async def ocpp(socket: WebSocket, ocpp_identity: str) -> None:
    """Accept one registered local charger and record its connection lifecycle."""
    if "ocpp1.6" not in socket.scope.get("subprotocols", []):
        log_event(logger, logging.INFO, "station.connection_rejected", reason="subprotocol")
        await socket.close(code=1008)
        return
    station_id: UUID | None = await run_in_threadpool(
        func=resolve_station, ocpp_identity=ocpp_identity
    )
    # Only registered chargers may connect, and each may have one local connection.
    if station_id is None or ocpp_identity in connections:
        log_event(
            logger,
            logging.INFO,
            "station.connection_rejected",
            reason="unknown_station" if station_id is None else "duplicate_connection",
            station_id=str(station_id) if station_id else None,
        )
        await socket.close(code=1008)
        return
    # No await between the check and reservation: this is atomic in one event loop.
    connections.add(ocpp_identity)
    accepted: bool = False
    try:
        # Confirm the offered OCPP subprotocol when accepting the WebSocket handshake.
        await socket.accept(subprotocol="ocpp1.6")
        accepted = True
        await run_in_threadpool(
            func=record_connection, ocpp_identity=ocpp_identity, state="connected"
        )
        log_event(logger, logging.INFO, "station.connected", station_id=str(station_id))
        charger: Charger = Charger(ocpp_identity=ocpp_identity, socket=SocketAdapter(socket=socket))
        await charger.start()
    except WebSocketDisconnect:
        pass
    finally:
        try:
            if accepted:
                await run_in_threadpool(
                    func=record_connection, ocpp_identity=ocpp_identity, state="disconnected"
                )
                log_event(logger, logging.INFO, "station.disconnected", station_id=str(station_id))
        finally:
            connections.discard(ocpp_identity)
