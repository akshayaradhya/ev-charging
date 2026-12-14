"""Check HTTP responses at station and session readiness boundaries."""

from typing import NoReturn

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from activity_service.main import app as activity_app
from app.main import app as gateway_app
from app.stations import api as station_api
from common import db
from session_service import api as session_api
from session_service import service


def test_invalid_station_id_returns_422() -> None:
    """Malformed identifiers are rejected before the station lookup."""
    app: FastAPI = FastAPI()
    app.include_router(router=station_api.router)
    with TestClient(app=app) as client:
        response = client.get(url="/stations/not-a-uuid")

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid Station ID: not-a-uuid"}


def test_readiness_reports_database_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """A database connection failure makes the readiness endpoint unavailable."""

    def unavailable() -> NoReturn:
        """Simulate a failed database connection."""
        raise psycopg.OperationalError("database unavailable")

    monkeypatch.setattr(target=service, name="connect", value=unavailable)
    app: FastAPI = FastAPI()
    app.include_router(router=session_api.router)
    with TestClient(app=app) as client:
        response = client.get(url="/health/ready")

    assert response.status_code == 503
    assert response.json() == {"detail": "session database unavailable"}


@pytest.mark.parametrize("application", [gateway_app, activity_app])
def test_service_readiness_checks_database(
    application: FastAPI, isolated_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gateway and activity report readiness only while their database is reachable."""
    client: TestClient = TestClient(app=application)
    response = client.get(url="/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}

    def unavailable() -> NoReturn:
        """Simulate a database connection failure."""
        raise psycopg.OperationalError("database unavailable")

    monkeypatch.setattr(target=db, name="connect", value=unavailable)
    response = client.get(url="/health/ready")
    assert response.status_code == 503
    assert response.json() == {"detail": "database unavailable"}
