"""Gateway client for transactionally protected session-service operations."""

import logging
import os
from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

import httpx
from ocpp.exceptions import InternalError, PropertyConstraintViolationError
from pydantic import TypeAdapter, ValidationError

from app.sessions.models import ChargingTagView, SessionObservation
from common.logging import log_event

logger: logging.Logger = logging.getLogger("ev.gateway")
TIMESTAMP: TypeAdapter[datetime] = TypeAdapter(datetime)


SESSION_SERVICE_URL: str = os.environ.get("SESSION_SERVICE_URL", "http://session:8001")


async def authorize_tag(id_tag: str) -> bool:
    """Check the current local tag state without making a session decision."""
    if not id_tag:
        return False
    try:
        async with httpx.AsyncClient(base_url=SESSION_SERVICE_URL, timeout=5.0) as client:
            response: httpx.Response = await client.get(
                url="/charging-tags", params={"id_tag": id_tag}
            )
    except httpx.RequestError as exc:
        raise InternalError(description="charging authorization unavailable") from exc
    if response.status_code == 404:
        try:
            body: object = response.json()
        except ValueError as exc:
            raise InternalError(description="invalid charging authorization response") from exc
        if isinstance(body, dict) and body.get("detail") == "charging tag not found":
            return False
        raise InternalError(description="charging authorization unavailable")
    if response.is_error:
        raise InternalError(description="charging authorization unavailable")
    try:
        tag: ChargingTagView = ChargingTagView.model_validate_json(json_data=response.content)
    except ValidationError as exc:
        raise InternalError(description="invalid charging authorization response") from exc
    return tag.active


async def session_request(
    method: str,
    path: str,
    payload: dict[str, Any],
    station_id: UUID,
    state: Literal["active", "completed"],
    transaction_id: int | None = None,
    connector_id: int | None = None,
) -> SessionObservation:
    """Retry one internal request once using the same transactionally stored key.

    The key is generated per gateway call, so it cannot identify charger retries
    after a lost OCPP response or a reconnect.
    """
    operation_id: str = str(uuid4())
    uncertain: bool = False
    async with httpx.AsyncClient(base_url=SESSION_SERVICE_URL, timeout=5.0) as client:
        for attempt in range(1, 3):
            try:
                response: httpx.Response = await client.request(
                    method=method, url=path, json=payload, headers={"Idempotency-Key": operation_id}
                )
            except httpx.RequestError as exc:
                uncertain = True
                log_event(
                    logger,
                    logging.WARNING,
                    "session.request_failed",
                    operation_id=operation_id,
                    attempt=attempt,
                    error_type=type(exc).__name__,
                )
                continue
            if response.status_code >= 500:
                uncertain = True
                log_event(
                    logger,
                    logging.WARNING,
                    "session.request_failed",
                    operation_id=operation_id,
                    attempt=attempt,
                    status_code=response.status_code,
                )
                continue
            if response.is_error:
                if uncertain:
                    break
                log_event(
                    logger,
                    logging.INFO,
                    "session.request_rejected",
                    operation_id=operation_id,
                    attempt=attempt,
                    status_code=response.status_code,
                )
                raise PropertyConstraintViolationError(description="session request rejected")
            try:
                result: SessionObservation = SessionObservation.model_validate_json(
                    response.content
                )
                if (
                    not response.is_success
                    or result.station_id != station_id
                    or result.state != state
                    or (transaction_id is not None and result.transaction_id != transaction_id)
                    or (connector_id is not None and result.connector_id != connector_id)
                    or (transaction_id is None and result.authorization_status == "not_checked")
                ):
                    raise ValueError("session response does not match the request")
                if transaction_id is None:
                    if (
                        result.started_at != TIMESTAMP.validate_python(payload["started_at"])
                        or result.meter_start_wh != payload["meter_start_wh"]
                    ):
                        raise ValueError("session start does not match the request")
                elif state == "completed":
                    if (
                        result.stopped_at != TIMESTAMP.validate_python(payload["stopped_at"])
                        or result.meter_stop_wh != payload["meter_stop_wh"]
                        or result.meter_stop_wh is None
                        or result.energy_wh != result.meter_stop_wh - result.meter_start_wh
                    ):
                        raise ValueError("session stop does not match the request")
                else:
                    expected: list[dict[str, Any]] = payload["readings"]
                    readings: list[tuple[datetime, int]] = [
                        (reading.observed_at, reading.energy_wh) for reading in result.readings
                    ]
                    # The requested batch follows any earlier readings in the response.
                    if not expected or readings[-len(expected) :] != [
                        (TIMESTAMP.validate_python(reading["observed_at"]), reading["energy_wh"])
                        for reading in expected
                    ]:
                        raise ValueError("session readings do not match the request")
            except (ValidationError, ValueError, TypeError, KeyError):
                uncertain = True
                log_event(
                    logger,
                    logging.WARNING,
                    "session.request_failed",
                    operation_id=operation_id,
                    attempt=attempt,
                    error_type="InvalidResponse",
                )
                continue
            log_event(
                logger,
                logging.INFO,
                "session.request_succeeded",
                operation_id=operation_id,
                attempt=attempt,
                transaction_id=result.transaction_id,
            )
            return result
    log_event(logger, logging.WARNING, "session.outcome_unknown", operation_id=operation_id)
    raise InternalError(description="session service unavailable; outcome may be unknown")
