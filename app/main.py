"""Operator inventory API and the locally scoped OCPP 1.6 gateway."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

import httpx
import psycopg
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from ocpp.exceptions import InternalError, PropertyConstraintViolationError, SecurityError
from ocpp.routing import on
from ocpp.v16 import ChargePoint, call_result
from ocpp.v16.enums import Action
from pydantic import BaseModel, Field, StrictInt, field_validator

from app.db import connect, initialize

SESSION_SERVICE_URL: str = os.environ.get("SESSION_SERVICE_URL", "http://session:8001")

# Safe only with one event loop and one process; see docs/first-slice.md.
connections: set[str] = set()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize storage and invalidate connection state from an earlier process."""
    await run_in_threadpool(initialize)
    yield


app: FastAPI = FastAPI(lifespan=lifespan)


class Registration(BaseModel):
    """Operator-supplied OCPP identity and physical connector numbers."""

    identity: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="Unique local OCPP charger identity.",
    )
    connectors: list[StrictInt] = Field(
        min_length=1, max_length=100, description="Distinct positive physical connector numbers."
    )

    @field_validator("connectors")
    @classmethod
    def valid_connectors(cls, value: list[int]) -> list[int]:
        """Reject duplicate IDs and values outside PostgreSQL's integer range."""
        if any(n <= 0 or n > 2_147_483_647 for n in value) or len(set(value)) != len(value):
            raise ValueError("connector IDs must be distinct positive 32-bit integers")
        return value


class RegisteredStation(Registration):
    """Station identity and connector numbers returned after a successful registration."""

    id: UUID = Field(description="Platform-assigned stable station identifier.")


class ConnectorObservation(BaseModel):
    """Most recently received status report for one registered connector."""

    connector_id: int = Field(description="Physical connector number within this station.")
    status: str | None = Field(
        description="Last charger-reported OCPP status, or null before a report."
    )
    error_code: str | None = Field(description="Error code accompanying the last status report.")
    device_timestamp: datetime | None = Field(description="Charger observation time, if provided.")
    received_at: datetime | None = Field(description="Time the platform received the last report.")


class StationObservation(BaseModel):
    """Persisted registration and last-known observations; these may be stale."""

    id: UUID = Field(description="Platform-assigned station identifier.")
    identity: str = Field(description="Registered OCPP charger identity.")
    boot_at: datetime | None = Field(description="Time of the last accepted boot.")
    connection_state: Literal["unknown", "connected", "disconnected"] = Field(
        description="Last observed transport state, not a health guarantee."
    )
    connection_observed_at: datetime | None = Field(
        description="Time of the last connection event or startup reconciliation."
    )
    connectors: list[ConnectorObservation] = Field(
        description="Registered connectors and their last reports."
    )


@app.post("/stations", status_code=201, response_model=RegisteredStation)
def register(data: Registration) -> RegisteredStation:
    """Atomically register a station and its connectors; reject duplicate identity."""
    station_id: UUID = uuid4()
    try:
        with connect() as conn:
            conn.execute(
                "INSERT INTO stations (id, identity) VALUES (%s, %s)",
                (station_id, data.identity),
            )
            for connector in data.connectors:
                conn.execute(
                    "INSERT INTO connectors (station_id, connector_id) VALUES (%s, %s)",
                    (station_id, connector),
                )
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(409, "station identity already registered") from exc
    return RegisteredStation(id=station_id, identity=data.identity, connectors=data.connectors)


@app.get("/stations/{station_id}", response_model=StationObservation)
def station(station_id: str) -> StationObservation:
    """Return registration and last-known connection and connector observations."""
    try:
        station_uuid: UUID = UUID(station_id)
    except ValueError as exc:
        raise HTTPException(404, "station not found") from exc
    with connect() as conn:
        row: dict[str, Any] | None = conn.execute(
            "SELECT * FROM stations WHERE id = %s", (station_uuid,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "station not found")
        row["connectors"] = conn.execute(
            """SELECT connector_id, status, error_code, device_timestamp, received_at
               FROM connectors WHERE station_id = %s ORDER BY connector_id""",
            (station_uuid,),
        ).fetchall()
    return StationObservation.model_validate(row)


def station_exists(identity: str) -> bool:
    """Check whether an OCPP identity has been registered."""
    with connect() as conn:
        return (
            conn.execute("SELECT 1 FROM stations WHERE identity = %s", (identity,)).fetchone()
            is not None
        )


def resolve_station(identity: str, connector_id: int | None = None) -> UUID | None:
    """Resolve a registered identity and optionally its physical connector."""
    with connect() as conn:
        row: dict[str, Any] | None = conn.execute(
            """SELECT s.id FROM stations s WHERE s.identity = %s AND
               (%s::integer IS NULL OR EXISTS (SELECT 1 FROM connectors c
               WHERE c.station_id = s.id AND c.connector_id = %s))""",
            (identity, connector_id, connector_id),
        ).fetchone()
        return UUID(str(row["id"])) if row else None


async def session_request(
    method: str, path: str, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Retry one internal request once using the same transactionally stored key.

    The key is generated per gateway call, so it cannot identify charger retries
    after a lost OCPP response or a reconnect.
    """
    operation_id: str = str(uuid4())
    async with httpx.AsyncClient(base_url=SESSION_SERVICE_URL, timeout=5.0) as client:
        for _ in range(2):
            try:
                response: httpx.Response = await client.request(
                    method, path, json=payload, headers={"Idempotency-Key": operation_id}
                )
            except httpx.RequestError:
                continue
            if response.status_code >= 500:
                continue
            if response.is_error:
                raise PropertyConstraintViolationError("session request rejected")
            body: dict[str, Any] = response.json()
            return body
    raise InternalError("session service unavailable; outcome may be unknown")


@app.get("/sessions/{transaction_id}")
async def get_session(transaction_id: int) -> dict[str, Any]:
    """Proxy the authoritative session view to an operator."""
    try:
        async with httpx.AsyncClient(base_url=SESSION_SERVICE_URL, timeout=5.0) as client:
            response: httpx.Response = await client.get(f"/sessions/{transaction_id}")
    except httpx.RequestError as exc:
        raise HTTPException(503, "session service unavailable") from exc
    if response.status_code == 404:
        raise HTTPException(404, "session not found")
    if response.is_error:
        raise HTTPException(502, "session service failed")
    body: dict[str, Any] = response.json()
    return body


@app.get("/stations/{station_id}/sessions")
async def list_sessions(station_id: UUID) -> list[dict[str, Any]]:
    """List up to 100 recent sessions for a station through the operator API."""
    try:
        async with httpx.AsyncClient(base_url=SESSION_SERVICE_URL, timeout=5.0) as client:
            response: httpx.Response = await client.get(f"/stations/{station_id}/sessions")
    except httpx.RequestError as exc:
        raise HTTPException(503, "session service unavailable") from exc
    if response.is_error:
        raise HTTPException(502, "session service failed")
    body: list[dict[str, Any]] = response.json()
    return body


def record_connection(identity: str, state: Literal["connected", "disconnected"]) -> None:
    """Persist the latest transport observation for a registered station."""
    with connect() as conn:
        conn.execute(
            "UPDATE stations SET connection_state = %s, connection_observed_at = now() "
            "WHERE identity = %s",
            (state, identity),
        )


def record_boot(identity: str, observed_at: datetime) -> None:
    """Persist the server's receipt time before accepting the boot."""
    with connect() as conn:
        conn.execute(
            "UPDATE stations SET boot_at = %s WHERE identity = %s", (observed_at, identity)
        )


def record_status(
    identity: str, connector_id: int, error_code: str, status: str, timestamp: str | None
) -> bool:
    """Store the latest received physical connector report, returning whether it exists."""
    with connect() as conn:
        result: psycopg.Cursor[dict[str, Any]] = conn.execute(
            """UPDATE connectors SET status = %s, error_code = %s,
               device_timestamp = %s, received_at = now()
               WHERE station_id = (SELECT id FROM stations WHERE identity = %s)
               AND connector_id = %s""",
            (status, error_code, timestamp, identity, connector_id),
        )
        return result.rowcount == 1


class SocketAdapter:
    """Adapt Starlette's WebSocket interface to the OCPP library's send/recv API."""

    def __init__(self, socket: WebSocket) -> None:
        """Wrap an accepted WebSocket."""
        self.socket: WebSocket = socket

    async def recv(self) -> str:
        """Receive one text frame or propagate a disconnect."""
        return await self.socket.receive_text()

    async def send(self, message: str) -> None:
        """Send an OCPP JSON text frame."""
        await self.socket.send_text(message)


class Charger(ChargePoint):  # type: ignore[misc]  # OCPP is untyped.
    """Handle the supported charger-initiated messages on one connection."""

    def __init__(self, identity: str, socket: SocketAdapter) -> None:
        """Create a connection that must boot before reporting status."""
        super().__init__(identity, socket)
        self.booted: bool = False

    @on(Action.boot_notification)  # type: ignore[misc]  # OCPP is untyped.
    async def boot(self, charge_point_vendor: str, charge_point_model: str, **kwargs: Any) -> Any:
        """Commit the boot observation, then return an accepted boot response."""
        now: datetime = datetime.now(UTC)
        await run_in_threadpool(record_boot, self.id, now)
        self.booted = True
        return call_result.BootNotification(
            current_time=now.isoformat(), interval=300, status="Accepted"
        )

    @on(Action.status_notification)  # type: ignore[misc]  # OCPP is untyped.
    async def status(
        self,
        connector_id: int,
        error_code: str,
        status: str,
        timestamp: str | None = None,
        **kwargs: Any,
    ) -> Any:
        """Commit a registered connector's latest report before acknowledging it."""
        if not self.booted:
            raise SecurityError("BootNotification required first")
        # Connector 0 describes the station as a whole, not a physical connector.
        found: bool = await run_in_threadpool(
            record_status, self.id, connector_id, error_code, status, timestamp
        )
        if not found:
            raise PropertyConstraintViolationError("connector is not registered")
        return call_result.StatusNotification()

    async def station_id(self, connector_id: int | None = None) -> UUID:
        """Require a booted charger and resolve its registered station/connector."""
        if not self.booted:
            raise SecurityError("BootNotification required first")
        station_id: UUID | None = await run_in_threadpool(resolve_station, self.id, connector_id)
        if station_id is None:
            raise PropertyConstraintViolationError("station or connector is not registered")
        return station_id

    @on(Action.start_transaction)  # type: ignore[misc]  # OCPP is untyped.
    async def start_transaction(
        self, connector_id: int, id_tag: str, meter_start: int, timestamp: str, **kwargs: Any
    ) -> Any:
        """Accept demo tags after the session authority commits a transaction."""
        station_id: UUID = await self.station_id(connector_id)
        result: dict[str, Any] = await session_request(
            "POST",
            "/sessions",
            {
                "station_id": str(station_id),
                "connector_id": connector_id,
                "started_at": timestamp,
                "meter_start_wh": meter_start,
            },
        )
        return call_result.StartTransaction(
            transaction_id=result["transaction_id"], id_tag_info={"status": "Accepted"}
        )

    @on(Action.meter_values)  # type: ignore[misc]  # OCPP is untyped.
    async def meter_values(
        self,
        connector_id: int,
        meter_value: list[dict[str, Any]],
        transaction_id: int | None = None,
        **kwargs: Any,
    ) -> Any:
        """Store ordered cumulative whole-Wh import readings for an active transaction."""
        station_id: UUID = await self.station_id(connector_id)
        if transaction_id is None:
            raise PropertyConstraintViolationError("transactionId is required")
        readings: list[dict[str, Any]] = []
        try:
            for sample in meter_value:
                values: list[dict[str, Any]] = sample["sampled_value"]
                if len(values) != 1:
                    raise ValueError("exactly one sampled value is supported")
                value: dict[str, Any] = values[0]
                if (
                    value.get("measurand", "Energy.Active.Import.Register")
                    != "Energy.Active.Import.Register"
                    or value.get("unit", "Wh") != "Wh"
                    or value.get("format", "Raw") != "Raw"
                ):
                    raise ValueError("only raw import register readings in Wh are supported")
                raw: str = value["value"]
                if not raw.isascii() or not raw.isdigit() or len(raw) > 10:
                    raise ValueError("reading must be whole nonnegative Wh")
                readings.append({"observed_at": sample["timestamp"], "energy_wh": int(raw)})
        except (KeyError, TypeError, ValueError) as exc:
            raise PropertyConstraintViolationError("unsupported meter reading") from exc
        await session_request(
            "POST",
            f"/sessions/{transaction_id}/readings",
            {
                "station_id": str(station_id),
                "connector_id": connector_id,
                "readings": readings,
            },
        )
        return call_result.MeterValues()

    @on(Action.stop_transaction)  # type: ignore[misc]  # OCPP is untyped.
    async def stop_transaction(
        self, meter_stop: int, timestamp: str, transaction_id: int, **kwargs: Any
    ) -> Any:
        """Complete the matching station-owned session after validating the final meter."""
        station_id: UUID = await self.station_id()
        if kwargs.get("transaction_data"):
            raise PropertyConstraintViolationError("transactionData is not supported")
        await session_request(
            "POST",
            f"/sessions/{transaction_id}/stop",
            {
                "station_id": str(station_id),
                "stopped_at": timestamp,
                "meter_stop_wh": meter_stop,
            },
        )
        return call_result.StopTransaction(id_tag_info={"status": "Accepted"})


@app.websocket("/ocpp/{identity}")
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
