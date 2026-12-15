"""Gateway client for transactionally protected session-service operations."""

import logging
import os
from typing import Any
from uuid import uuid4

import httpx
from ocpp.exceptions import InternalError, PropertyConstraintViolationError
from pydantic import ValidationError

from app.sessions.models import ChargingTagView
from common.logging import log_event

logger: logging.Logger = logging.getLogger("ev.gateway")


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
    method: str, path: str, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Retry one internal request once using the same transactionally stored key.

    The key is generated per gateway call, so it cannot identify charger retries
    after a lost OCPP response or a reconnect.
    """
    operation_id: str = str(uuid4())
    async with httpx.AsyncClient(base_url=SESSION_SERVICE_URL, timeout=5.0) as client:
        for attempt in range(1, 3):
            try:
                response: httpx.Response = await client.request(
                    method=method, url=path, json=payload, headers={"Idempotency-Key": operation_id}
                )
            except httpx.RequestError as exc:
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
                log_event(
                    logger,
                    logging.INFO,
                    "session.request_rejected",
                    operation_id=operation_id,
                    attempt=attempt,
                    status_code=response.status_code,
                )
                raise PropertyConstraintViolationError(description="session request rejected")
            body: dict[str, Any] = response.json()
            transaction_id: Any = body.get("transaction_id") if isinstance(body, dict) else None
            log_event(
                logger,
                logging.INFO,
                "session.request_succeeded",
                operation_id=operation_id,
                attempt=attempt,
                transaction_id=transaction_id if isinstance(transaction_id, int) else None,
            )
            return body
    log_event(logger, logging.WARNING, "session.outcome_unknown", operation_id=operation_id)
    raise InternalError(description="session service unavailable; outcome may be unknown")
