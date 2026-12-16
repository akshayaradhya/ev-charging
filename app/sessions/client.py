"""Gateway client for transactionally protected session-service operations."""

import logging
import os
from datetime import datetime
from enum import StrEnum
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
SESSION_REQUEST_TIMEOUT_SECONDS: float = 5.0
SESSION_REQUEST_ATTEMPTS: int = 2


class SessionOperation(StrEnum):
    """Gateway operations that change an authoritative session."""

    START = "start"
    READINGS = "readings"
    STOP = "stop"


def is_expected_not_found(response: httpx.Response, detail: str) -> bool:
    """Recognize a specific session-service status 404 without treating route errors as data."""
    if response.status_code != 404:
        return False
    try:
        body: object = response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("detail") == detail


def parse_charging_tag_response(response: httpx.Response) -> ChargingTagView | None:
    """Return a tag or a confirmed miss; reject other upstream responses."""
    if is_expected_not_found(response=response, detail="charging tag not found"):
        return None
    if not response.is_success:
        raise ValueError("session service failed")
    try:
        return ChargingTagView.model_validate_json(json_data=response.content)
    except ValidationError as exc:
        raise ValueError("session service returned invalid data") from exc


async def authorize_tag(id_tag: str) -> bool:
    """Check the current local tag state without making a session decision."""
    if not id_tag:
        return False
    try:
        async with httpx.AsyncClient(
            base_url=SESSION_SERVICE_URL, timeout=SESSION_REQUEST_TIMEOUT_SECONDS
        ) as client:
            response: httpx.Response = await client.get(
                url="/charging-tags", params={"id_tag": id_tag}
            )
    except httpx.RequestError as exc:
        raise InternalError(description="charging authorization unavailable") from exc
    try:
        tag: ChargingTagView | None = parse_charging_tag_response(response=response)
    except ValueError as exc:
        raise InternalError(description="charging authorization unavailable") from exc
    return tag is not None and tag.active


def validate_start_response(result: SessionObservation, payload: dict[str, Any]) -> None:
    """Check the reported start and its authorization decision."""
    if (
        result.authorization_status == "not_checked"
        or result.started_at != TIMESTAMP.validate_python(payload["started_at"])
        or result.meter_start_wh != payload["meter_start_wh"]
    ):
        raise ValueError("session start does not match the request")


def validate_readings_response(result: SessionObservation, payload: dict[str, Any]) -> None:
    """Check that the reported batch was appended in order."""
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


def validate_stop_response(result: SessionObservation, payload: dict[str, Any]) -> None:
    """Check the reported stop and calculated energy."""
    if (
        result.stopped_at != TIMESTAMP.validate_python(payload["stopped_at"])
        or result.meter_stop_wh != payload["meter_stop_wh"]
        or result.meter_stop_wh is None
        or result.energy_wh != result.meter_stop_wh - result.meter_start_wh
    ):
        raise ValueError("session stop does not match the request")


def validate_session_response(
    response: httpx.Response,
    operation: SessionOperation,
    payload: dict[str, Any],
    station_id: UUID,
    transaction_id: int | None,
    connector_id: int | None,
) -> SessionObservation:
    """Validate the session snapshot and its relationship to the reported operation."""
    result: SessionObservation = SessionObservation.model_validate_json(response.content)
    expected_state: Literal["active", "completed"] = (
        "completed" if operation == SessionOperation.STOP else "active"
    )
    if (
        not response.is_success
        or result.station_id != station_id
        or result.state != expected_state
        or (transaction_id is not None and result.transaction_id != transaction_id)
        or (connector_id is not None and result.connector_id != connector_id)
    ):
        raise ValueError("session response does not match the request")
    if operation == SessionOperation.START:
        validate_start_response(result=result, payload=payload)
    elif operation == SessionOperation.READINGS:
        validate_readings_response(result=result, payload=payload)
    else:
        validate_stop_response(result=result, payload=payload)
    return result


async def session_request(
    method: str,
    path: str,
    payload: dict[str, Any],
    station_id: UUID,
    operation: SessionOperation,
    transaction_id: int | None = None,
    connector_id: int | None = None,
) -> SessionObservation:
    """Retry one internal request once using the same transactionally stored key.

    The key is generated per gateway call, so it cannot identify charger retries
    after a lost OCPP response or a reconnect.
    """
    operation_id: str = str(uuid4())
    uncertain: bool = False
    async with httpx.AsyncClient(
        base_url=SESSION_SERVICE_URL, timeout=SESSION_REQUEST_TIMEOUT_SECONDS
    ) as client:
        for attempt in range(1, SESSION_REQUEST_ATTEMPTS + 1):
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
                result: SessionObservation = validate_session_response(
                    response=response,
                    operation=operation,
                    payload=payload,
                    station_id=station_id,
                    transaction_id=transaction_id,
                    connector_id=connector_id,
                )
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
