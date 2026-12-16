"""Check gateway handling of malformed or mismatched session service responses."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import HTTPException
from ocpp.exceptions import InternalError, PropertyConstraintViolationError

from app.ocpp.charger import Charger, SocketAdapter
from app.sessions.api import get_session
from app.sessions.client import SessionOperation, session_request


@pytest.mark.parametrize(
    ("body", "expected_status"),
    [
        ({"detail": "session not found"}, 404),
        ({"detail": "Not Found"}, 502),
        ([], 502),
        (None, 502),
    ],
)
def test_session_lookup_distinguishes_missing_session_from_upstream_error(
    monkeypatch: pytest.MonkeyPatch, body: object, expected_status: int
) -> None:
    """Only the session service's explicit missing-session response becomes a status 404."""
    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def handle(request: httpx.Request) -> httpx.Response:
        """Return a missing route, missing session, or malformed error."""
        if body is None:
            return httpx.Response(404, content=b"not json")
        return httpx.Response(404, json=body)

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Route requests to the controlled response."""
        return original(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_session(transaction_id=1))
    assert exc.value.status_code == expected_status


def session_response(station_id: UUID, transaction_id: int) -> dict[str, Any]:
    """Build an active session response that tests can adjust for an operation."""
    return {
        "id": str(uuid4()),
        "transaction_id": transaction_id,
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
    }


@pytest.mark.parametrize("content", [b"not json", b"[]", b"{}"])
def test_session_lookup_rejects_invalid_upstream_data(
    monkeypatch: pytest.MonkeyPatch, content: bytes
) -> None:
    """Invalid upstream payloads become a gateway error, not a successful response."""
    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Return a client with an invalid session-service response."""
        return original(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, content=content)),
            **kwargs,
        )

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_session(transaction_id=1))
    assert exc.value.status_code == 502


def test_session_lookup_checks_transaction_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """A well-formed session for a different transaction is not returned."""
    body: dict[str, Any] = session_response(station_id=uuid4(), transaction_id=2)
    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Return a different but otherwise valid session."""
        return original(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)), **kwargs
        )

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_session(transaction_id=1))
    assert exc.value.status_code == 502
    assert asyncio.run(get_session(transaction_id=2)).transaction_id == 2
    for field, value in (
        ("transaction_id", True),
        ("connector_id", "1"),
        ("meter_start_wh", False),
        ("meter_stop_wh", "1"),
        ("energy_wh", True),
    ):
        original_value: Any = body[field]
        body[field] = value
        with pytest.raises(HTTPException) as invalid:
            asyncio.run(get_session(transaction_id=2))
        assert invalid.value.status_code == 502
        body[field] = original_value
    body["readings"] = [
        {
            "observed_at": "2026-01-01T00:00:00Z",
            "received_at": "2026-01-01T00:00:00Z",
            "energy_wh": True,
        }
    ]
    with pytest.raises(HTTPException) as invalid_reading:
        asyncio.run(get_session(transaction_id=2))
    assert invalid_reading.value.status_code == 502


@pytest.mark.parametrize("operation", ["start", "readings", "stop"])
@pytest.mark.parametrize(
    "bad_response",
    ["malformed", "empty", "wrong_transaction", "wrong_state", "missing_details", "wrong_value"],
)
def test_ocpp_mutations_do_not_acknowledge_invalid_responses(
    monkeypatch: pytest.MonkeyPatch, operation: str, bad_response: str
) -> None:
    """Retry with one key and report an uncertain outcome instead of OCPP success."""
    station_id: UUID = uuid4()
    attempts: list[str] = []
    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def handle(request: httpx.Request) -> httpx.Response:
        """Return an invalid response for a potentially committed operation."""
        attempts.append(request.headers["Idempotency-Key"])
        if bad_response == "malformed":
            return httpx.Response(200, content=b"not json")
        if bad_response == "empty":
            return httpx.Response(200, json={})
        body: dict[str, Any] = session_response(
            station_id=station_id, transaction_id=7 if operation == "start" else 8
        )
        if operation == "stop":
            body.update(
                state="completed", stopped_at="2026-01-01T00:00:00Z", meter_stop_wh=1, energy_wh=1
            )
        elif operation == "readings":
            body["readings"] = [
                {
                    "observed_at": "2026-01-01T00:00:00Z",
                    "received_at": "2026-01-01T00:00:00Z",
                    "energy_wh": 1,
                }
            ]
        if bad_response == "wrong_transaction":
            # Start has no known transaction yet: a boolean is not a valid transaction ID.
            body["transaction_id"] = True if operation == "start" else 9
        elif bad_response == "wrong_state":
            body["state"] = "active" if operation == "stop" else "completed"
        elif bad_response == "missing_details":
            del body["readings"]
        elif operation == "start":
            body["meter_start_wh"] = 2
        elif operation == "readings":
            body["readings"] = []
        else:
            body["meter_stop_wh"] = 2
        return httpx.Response(200, json=body)

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Route gateway requests through a controlled session-service response."""
        return original(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    monkeypatch.setattr(Charger, "resolve_station_id", AsyncMock(return_value=station_id))
    charger: Charger = Charger(ocpp_identity="demo", socket=SocketAdapter(socket=Mock()))
    with pytest.raises(InternalError):
        if operation == "start":
            asyncio.run(
                charger.start_transaction(
                    connector_id=1, id_tag="DEMO", meter_start=0, timestamp="2026-01-01T00:00:00Z"
                )
            )
        elif operation == "readings":
            asyncio.run(
                charger.meter_values(
                    connector_id=1,
                    transaction_id=8,
                    meter_value=[
                        {"timestamp": "2026-01-01T00:00:00Z", "sampled_value": [{"value": "1"}]}
                    ],
                )
            )
        else:
            asyncio.run(
                charger.stop_transaction(
                    transaction_id=8, meter_stop=1, timestamp="2026-01-01T00:00:00Z"
                )
            )
    assert len(attempts) == 2 and attempts[0] == attempts[1]


def test_rejection_after_uncertain_attempt_remains_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    """A later rejection cannot prove whether the first attempt committed."""
    station_id: UUID = uuid4()
    responses: list[httpx.Response] = [
        httpx.Response(200, content=b"invalid"),
        httpx.Response(409, json={"detail": "conflict"}),
    ]
    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Return an invalid response followed by a rejection."""
        return original(transport=httpx.MockTransport(lambda request: responses.pop(0)), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    with pytest.raises(InternalError):
        asyncio.run(
            session_request(
                method="POST",
                path="/sessions",
                payload={},
                station_id=station_id,
                operation=SessionOperation.START,
            )
        )


def test_invalid_response_can_be_recovered_with_same_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """A valid response to a retry can resolve the gateway's uncertainty."""
    station_id: UUID = uuid4()
    keys: list[str] = []
    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def handle(request: httpx.Request) -> httpx.Response:
        """Return invalid JSON followed by a valid decision."""
        keys.append(request.headers["Idempotency-Key"])
        if len(keys) == 1:
            return httpx.Response(200, content=b"invalid")
        return httpx.Response(201, json=session_response(station_id=station_id, transaction_id=3))

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Route calls through the controlled transport."""
        return original(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    result = asyncio.run(
        session_request(
            method="POST",
            path="/sessions",
            payload={"started_at": "2026-01-01T00:00:00Z", "meter_start_wh": 0},
            station_id=station_id,
            connector_id=1,
            operation=SessionOperation.START,
        )
    )
    assert result.transaction_id == 3
    assert len(keys) == 2 and keys[0] == keys[1]


def test_first_rejection_is_still_reported_as_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """A definitive first response retains the existing protocol error."""
    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Return a session-service conflict."""
        return original(
            transport=httpx.MockTransport(lambda request: httpx.Response(409)), **kwargs
        )

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    with pytest.raises(PropertyConstraintViolationError):
        asyncio.run(
            session_request(
                method="POST",
                path="/sessions",
                payload={},
                station_id=uuid4(),
                operation=SessionOperation.START,
            )
        )
