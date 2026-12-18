"""Adapt a WebSocket and handle the supported OCPP charger messages."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import WebSocket
from fastapi.concurrency import run_in_threadpool
from ocpp.exceptions import PropertyConstraintViolationError, SecurityError
from ocpp.routing import on
from ocpp.v16 import ChargePoint, call_result
from ocpp.v16.enums import (
    Action,
    AuthorizationStatus,
    Measurand,
    RegistrationStatus,
    UnitOfMeasure,
    ValueFormat,
)

from app.sessions.client import SessionOperation, authorize_tag, session_request
from app.sessions.models import SessionObservation
from app.stations.repository import record_boot, record_status, resolve_station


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
        await self.socket.send_text(data=message)


class Charger(ChargePoint):  # type: ignore[misc]  # OCPP is untyped.
    """Handle the supported charger-initiated messages on one connection."""

    def __init__(self, ocpp_identity: str, socket: SocketAdapter) -> None:
        """Create a connection that must boot before reporting status."""
        super().__init__(id=ocpp_identity, connection=socket)
        self.booted: bool = False

    @on(action=Action.boot_notification)  # type: ignore[misc]  # OCPP is untyped.
    async def boot(self, charge_point_vendor: str, charge_point_model: str, **kwargs: Any) -> Any:
        """Accept required OCPP vendor/model fields and persist the boot observation.

        This slice does not retain the device metadata. The OCPP library validates
        the required fields and dispatches them to these named parameters.
        """
        now: datetime = datetime.now(UTC)
        await run_in_threadpool(func=record_boot, ocpp_identity=self.id, observed_at=now)
        self.booted = True
        return call_result.BootNotification(
            current_time=now.isoformat(), interval=300, status=RegistrationStatus.accepted.value
        )

    @on(action=Action.status_notification)  # type: ignore[misc]  # OCPP is untyped.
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
            raise SecurityError(description="BootNotification required first")
        # Connector 0 describes the station as a whole, not a physical connector.
        found: bool = await run_in_threadpool(
            func=record_status,
            ocpp_identity=self.id,
            connector_id=connector_id,
            error_code=error_code,
            status=status,
            timestamp=timestamp,
        )
        if not found:
            raise PropertyConstraintViolationError(
                description="Connector is either not registered or multiple connectors "
                "found for given constraints."
            )
        return call_result.StatusNotification()

    async def resolve_station_id(self, connector_id: int | None = None) -> UUID:
        """Require a booted charger and resolve its registered station/connector."""
        if not self.booted:
            raise SecurityError(description="BootNotification required first")
        station_id: UUID | None = await run_in_threadpool(
            func=resolve_station, ocpp_identity=self.id, connector_id=connector_id
        )
        if station_id is None:
            raise PropertyConstraintViolationError(
                description="station or connector is not registered"
            )
        return station_id

    @on(action=Action.authorize)  # type: ignore[misc]  # OCPP is untyped.
    async def authorize(self, id_tag: str, **kwargs: Any) -> Any:
        """Return the current tag decision to a connected, booted charger."""
        await self.resolve_station_id()
        active: bool = await authorize_tag(id_tag=id_tag)
        return call_result.Authorize(
            id_tag_info={
                "status": AuthorizationStatus.accepted.value
                if active
                else AuthorizationStatus.invalid.value
            }
        )

    @on(action=Action.start_transaction)  # type: ignore[misc]  # OCPP is untyped.
    async def start_transaction(
        self, connector_id: int, id_tag: str, meter_start: int, timestamp: str, **kwargs: Any
    ) -> Any:
        """Return the charging permission decision and transaction ID for the start."""
        station_id: UUID = await self.resolve_station_id(connector_id=connector_id)
        result: SessionObservation = await session_request(
            method="POST",
            path="/sessions",
            payload={
                "station_id": str(station_id),
                "connector_id": connector_id,
                "started_at": timestamp,
                "meter_start_wh": meter_start,
                "id_tag": id_tag,
            },
            station_id=station_id,
            connector_id=connector_id,
            operation=SessionOperation.START,
        )
        return call_result.StartTransaction(
            transaction_id=result.transaction_id,
            id_tag_info={
                "status": AuthorizationStatus.accepted.value
                if result.authorization_status == "accepted"
                else AuthorizationStatus.invalid.value
            },
        )

    @on(action=Action.meter_values)  # type: ignore[misc]  # OCPP is untyped.
    async def meter_values(
        self,
        connector_id: int,
        meter_value: list[dict[str, Any]],
        transaction_id: int | None = None,
        **kwargs: Any,
    ) -> Any:
        """Store ordered cumulative whole-Wh import readings for an active transaction."""
        station_id: UUID = await self.resolve_station_id(connector_id=connector_id)
        if transaction_id is None:
            raise PropertyConstraintViolationError(description="transactionId is required")
        readings: list[dict[str, Any]] = []
        try:
            for sample in meter_value:
                # The OCPP library converts wire key sampledValue to sampled_value.
                values: list[dict[str, Any]] = sample["sampled_value"]
                if len(values) != 1:
                    raise ValueError("exactly one sampled value is supported")
                value: dict[str, Any] = values[0]
                # Energy.Active.Import.Register is OCPP's cumulative grid-to-charger
                # energy reading. We accept raw Wh; omitted fields use OCPP defaults.
                if (
                    value.get("measurand", Measurand.energy_active_import_register.value)
                    != Measurand.energy_active_import_register.value
                    or value.get("unit", UnitOfMeasure.wh.value) != UnitOfMeasure.wh.value
                    or value.get("format", ValueFormat.raw.value) != ValueFormat.raw.value
                ):
                    raise ValueError("only raw import register readings in Wh are supported")
                raw: object = value["value"]
                if (
                    not isinstance(raw, str)
                    or not raw.isascii()
                    or not raw.isdigit()
                    or len(raw) > 10
                ):
                    raise ValueError("reading must be a string of 1 to 10 ASCII digits in Wh")
                readings.append({"observed_at": sample["timestamp"], "energy_wh": int(raw)})
        except (KeyError, TypeError, ValueError) as exc:
            raise PropertyConstraintViolationError(description="unsupported meter reading") from exc
        await session_request(
            method="POST",
            path=f"/sessions/{transaction_id}/readings",
            payload={
                "station_id": str(station_id),
                "connector_id": connector_id,
                "readings": readings,
            },
            station_id=station_id,
            connector_id=connector_id,
            transaction_id=transaction_id,
            operation=SessionOperation.READINGS,
        )
        return call_result.MeterValues()

    @on(action=Action.stop_transaction)  # type: ignore[misc]  # OCPP is untyped.
    async def stop_transaction(
        self, meter_stop: int, timestamp: str, transaction_id: int, **kwargs: Any
    ) -> Any:
        """Complete the matching station-owned session after validating the final meter."""
        station_id: UUID = await self.resolve_station_id()
        if kwargs.get("transaction_data"):
            raise PropertyConstraintViolationError(description="transactionData is not supported")
        await session_request(
            method="POST",
            path=f"/sessions/{transaction_id}/stop",
            payload={
                "station_id": str(station_id),
                "stopped_at": timestamp,
                "meter_stop_wh": meter_stop,
            },
            station_id=station_id,
            transaction_id=transaction_id,
            operation=SessionOperation.STOP,
        )
        # The stop is a device report, not a new charging permission decision.
        return call_result.StopTransaction()
