"""Tests for the Kubernetes smoke test's gateway readiness check."""

import time
from email.message import Message
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

import pytest

from tests import kubernetes_smoke


def test_gateway_readiness_retries_temporary_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retry transient connection failures and unavailable responses."""
    request = Mock(
        side_effect=[URLError("connection refused"), HTTPError("url", 503, "", Message(), None), {}]
    )
    monkeypatch.setattr(kubernetes_smoke, "request", request)
    monkeypatch.setattr(time, "sleep", lambda _: None)

    kubernetes_smoke.wait_for_gateway()

    assert request.call_count == 3
    request.assert_called_with(path="/health/ready")


def test_gateway_readiness_fails_when_timeout_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail if the gateway remains unreachable until the deadline."""
    request = Mock(side_effect=URLError("connection refused"))
    monkeypatch.setattr(kubernetes_smoke, "request", request)
    monkeypatch.setattr(time, "monotonic", Mock(side_effect=[0.0, 60.0]))

    with pytest.raises(TimeoutError, match="gateway Service did not become ready"):
        kubernetes_smoke.wait_for_gateway()


def test_gateway_readiness_does_not_retry_unexpected_http_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Propagate unexpected HTTP errors without retrying."""
    request = Mock(side_effect=HTTPError("url", 404, "", Message(), None))
    monkeypatch.setattr(kubernetes_smoke, "request", request)

    with pytest.raises(HTTPError) as exc:
        kubernetes_smoke.wait_for_gateway()

    assert exc.value.code == 404
    assert request.call_count == 1
