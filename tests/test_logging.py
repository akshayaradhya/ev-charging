"""Exercise correlation and safe context in application logs."""

import asyncio
import io
import json
import logging
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from app.sessions.client import SessionOperation, session_request
from app.sessions.models import SessionObservation
from common.logging import EventFormatter


def test_retry_logs_share_operation_id_without_exposing_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed attempt and successful retry can be joined without payloads or URLs."""
    attempts: list[str] = []
    station_id: UUID = uuid4()

    def handle(request: httpx.Request) -> httpx.Response:
        """Fail once with a sensitive error, then return a session."""
        attempts.append(request.headers["Idempotency-Key"])
        if len(attempts) == 1:
            raise httpx.ConnectError("secret-url-and-payload", request=request)
        return httpx.Response(
            status_code=200,
            json={
                "id": str(uuid4()),
                "transaction_id": 42,
                "station_id": str(station_id),
                "connector_id": 1,
                "state": "active",
                "authorization_status": "accepted",
                "started_at": "2026-01-01T00:00:00Z",
                "meter_start_wh": 0,
                "stopped_at": None,
                "meter_stop_wh": None,
                "energy_wh": None,
                "readings": [],
            },
        )

    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Use a deterministic session service transport."""
        return original(transport=httpx.MockTransport(handler=handle), **kwargs)

    monkeypatch.setattr(target=httpx, name="AsyncClient", value=client_factory)
    output: io.StringIO = io.StringIO()
    handler: logging.StreamHandler[io.StringIO] = logging.StreamHandler(stream=output)
    handler.setFormatter(EventFormatter())
    logger: logging.Logger = logging.getLogger("ev.gateway")
    logger.addHandler(handler)
    original_level: int = logger.level
    logger.setLevel(logging.INFO)
    try:
        result: SessionObservation = asyncio.run(
            session_request(
                method="POST",
                path="/sessions",
                payload={
                    "secret": "charger-secret",
                    "started_at": "2026-01-01T00:00:00Z",
                    "meter_start_wh": 0,
                },
                station_id=station_id,
                connector_id=1,
                operation=SessionOperation.START,
            )
        )
    finally:
        logger.removeHandler(handler)
        logger.setLevel(original_level)
    records: list[dict[str, Any]] = [json.loads(line) for line in output.getvalue().splitlines()]
    assert result.transaction_id == 42
    assert attempts[0] == attempts[1] == records[0]["operation_id"] == records[1]["operation_id"]
    assert [record["event"] for record in records] == [
        "session.request_failed",
        "session.request_succeeded",
    ]
    assert records[1]["transaction_id"] == 42
    assert "secret" not in output.getvalue()
