"""Exercise validation at the gateway's OCPP handler boundary."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from ocpp.exceptions import InternalError, PropertyConstraintViolationError

from app.ocpp.charger import Charger, SocketAdapter
from app.sessions.api import get_charging_tag
from app.sessions.client import authorize_tag


def test_authorize_distinguishes_missing_tag_from_missing_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing service route is an error, not a decision about the credential."""
    detail: str = "charging tag not found"

    def handle(request: httpx.Request) -> httpx.Response:
        """Return either an explicit tag miss or a missing upstream route."""
        return httpx.Response(status_code=404, json={"detail": detail})

    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Route the client through the controlled session-service response."""
        return original(transport=httpx.MockTransport(handler=handle), **kwargs)

    monkeypatch.setattr(target=httpx, name="AsyncClient", value=client_factory)
    assert asyncio.run(main=authorize_tag(id_tag="test")) is False
    detail = "Not Found"
    with pytest.raises(InternalError):
        asyncio.run(main=authorize_tag(id_tag="test"))


@pytest.mark.parametrize(
    ("body", "expected_status"),
    [({"detail": "charging tag not found"}, 404), ({"detail": "Not Found"}, 502), (None, 502)],
)
def test_tag_lookup_distinguishes_upstream_errors(
    monkeypatch: pytest.MonkeyPatch, body: dict[str, str] | None, expected_status: int
) -> None:
    """Only an explicit upstream tag miss is reported as a missing tag."""

    def handle(request: httpx.Request) -> httpx.Response:
        """Return a tag miss, a missing route, or an invalid response."""
        if body is None:
            return httpx.Response(status_code=404, content=b"not json")
        return httpx.Response(status_code=404, json=body)

    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Route requests to the simulated session service."""
        return original(transport=httpx.MockTransport(handler=handle), **kwargs)

    monkeypatch.setattr(target=httpx, name="AsyncClient", value=client_factory)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main=get_charging_tag(id_tag="test"))
    assert exc.value.status_code == expected_status


@pytest.mark.parametrize("active", [True, False])
def test_tag_lookup_returns_same_decision_at_both_boundaries(
    monkeypatch: pytest.MonkeyPatch, active: bool
) -> None:
    """The operator API and OCPP authorization use the same validated response."""
    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def handle(request: httpx.Request) -> httpx.Response:
        """Return the current local charging permission."""
        return httpx.Response(200, json={"id_tag": "DEMO", "active": active, "version": 1})

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Route both gateway paths to the controlled service response."""
        return original(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    assert asyncio.run(authorize_tag(id_tag="DEMO")) is active
    assert asyncio.run(get_charging_tag(id_tag="DEMO")).active is active


@pytest.mark.parametrize("status", [200, 302, 500])
def test_invalid_tag_response_is_rejected_at_both_boundaries(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    """Malformed success and upstream errors never become authorization decisions."""
    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Return invalid or unsuccessful upstream data."""
        return original(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(status, content=b"invalid")
            ),
            **kwargs,
        )

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    with pytest.raises(InternalError):
        asyncio.run(authorize_tag(id_tag="DEMO"))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(get_charging_tag(id_tag="DEMO"))
    assert exc.value.status_code == 502


def test_meter_value_rejects_non_string_when_called_directly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject malformed readings even when library schema validation is bypassed."""
    monkeypatch.setattr(
        target=Charger, name="resolve_station_id", value=AsyncMock(return_value=uuid4())
    )
    charger: Charger = Charger(ocpp_identity="demo", socket=SocketAdapter(socket=Mock()))
    with pytest.raises(
        expected_exception=PropertyConstraintViolationError, match="unsupported meter reading"
    ):
        asyncio.run(
            main=charger.meter_values(
                connector_id=1,
                transaction_id=1,
                meter_value=[
                    {"timestamp": "2026-01-01T00:00:00Z", "sampled_value": [{"value": 1}]}
                ],
            )
        )
