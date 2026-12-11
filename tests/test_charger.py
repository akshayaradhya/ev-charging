"""Exercise validation at the gateway's OCPP handler boundary."""

import asyncio
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from ocpp.exceptions import PropertyConstraintViolationError

from app.ocpp.charger import Charger, SocketAdapter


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
