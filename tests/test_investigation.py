"""Verify station discovery and investigation after a charger disconnects."""

import os
import subprocess
import sys
import time
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.sessions import api as session_proxy
from app.stations import activity as activity_proxy
from common.broker import QUEUE, connect_broker, declare_queue
from common.db import connect
from migrations.runner import migrate
from tests.test_end_to_end import free_port, start_server, stop_server


def test_operator_investigates_disconnect(
    isolated_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real charger disconnect leaves the session active and its events discoverable."""
    migrate(service="station")
    migrate(service="session")
    with connect() as conn:
        conn.execute(
            query="INSERT INTO charging_tags (id_tag, active, version) VALUES (%s, %s, 1)",
            params=("DEMO", True),
        )
    migrate(service="activity")
    broker: Any = connect_broker()
    channel: Any = broker.channel()
    declare_queue(channel=channel)
    channel.queue_purge(queue=QUEUE)
    broker.close()
    gateway_port: int = free_port()
    session_port: int = free_port()
    activity_port: int = free_port()
    base: str = f"http://127.0.0.1:{gateway_port}"
    monkeypatch.setenv(name="ACTIVITY_SERVICE_URL", value=f"http://127.0.0.1:{activity_port}")
    session_service: subprocess.Popen[bytes] = start_server(
        port=session_port, module="session_service.main:app"
    )
    activity_service: subprocess.Popen[bytes] | None = None
    gateway: subprocess.Popen[bytes] | None = None
    processes: list[subprocess.Popen[bytes]] = []
    try:
        activity_service = start_server(port=activity_port, module="activity_service.main:app")
        gateway = start_server(port=gateway_port, session_url=f"http://127.0.0.1:{session_port}")
        empty: httpx.Response = httpx.get(url=f"{base}/stations")
        assert empty.status_code == 200
        assert empty.json() == {"stations": [], "next_after": None}
        for module in (
            "session_service.publisher",
            "app.stations.publisher",
            "activity_service.consumer",
        ):
            processes.append(
                subprocess.Popen(
                    args=[sys.executable, "-m", module],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=os.environ.copy(),
                )
            )
        identity: str = f"investigate-{uuid4().hex}"
        station_ids: list[str] = []
        for ocpp_identity in (identity, f"other-{uuid4().hex}", f"other-{uuid4().hex}"):
            response: httpx.Response = httpx.post(
                url=f"{base}/stations", json={"ocpp_identity": ocpp_identity, "connectors": [1, 2]}
            )
            assert response.status_code == 201
            station_ids.append(response.json()["id"])
        station_id: str = station_ids[0]
        # UUID cursor walks every station exactly once in this fixed dataset.
        listed: list[dict[str, Any]] = []
        after_id: str | None = None
        while True:
            params: dict[str, str | int] = {"limit": 1}
            if after_id is not None:
                params["after_id"] = after_id
            response = httpx.get(url=f"{base}/stations", params=params)
            assert response.status_code == 200
            page: dict[str, Any] = response.json()
            listed.extend(page["stations"])
            after_id = page["next_after"]
            if after_id is None:
                break
        assert [item["id"] for item in listed] == sorted(station_ids)
        assert all([c["connector_id"] for c in item["connectors"]] == [1, 2] for item in listed)
        assert httpx.get(url=f"{base}/stations", params={"limit": 0}).status_code == 422
        assert httpx.get(url=f"{base}/stations", params={"after_id": "bad"}).status_code == 422
        result: subprocess.CompletedProcess[str] = subprocess.run(
            args=[
                sys.executable,
                "-m",
                "app.simulator",
                "--url",
                f"ws://127.0.0.1:{gateway_port}/ocpp",
                "--ocpp-identity",
                identity,
                "--session",
                "--disconnect-after-start",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        transaction_id: int = int(result.stdout.split("Started transaction: ")[1].split(";")[0])
        deadline: float = time.monotonic() + 25
        seen: set[str] = set()
        state: dict[str, Any] = {}
        while time.monotonic() < deadline:
            assert all(process.poll() is None for process in processes)
            state = httpx.get(url=f"{base}/stations/{station_id}").json()
            response = httpx.get(url=f"{base}/stations/{station_id}/activity")
            assert response.status_code == 200, response.text
            seen = {item["event_type"] for item in response.json()}
            if (
                state["connection_state"] == "disconnected"
                and {
                    "station.connected",
                    "station.disconnected",
                    "connector.status_reported",
                    "session.started",
                }
                <= seen
            ):
                break
            time.sleep(0.1)
        assert state["connection_state"] == "disconnected"
        assert state["connectors"][0]["status"] == "Available"
        assert {
            "station.connected",
            "station.disconnected",
            "connector.status_reported",
            "session.started",
        } <= seen
        assert "session.completed" not in seen
        history: httpx.Response = httpx.get(url=f"{base}/stations/{station_id}/sessions")
        assert history.status_code == 200
        session: dict[str, Any] = history.json()[0]
        assert session["transaction_id"] == transaction_id
        assert session["state"] == "active" and session["stopped_at"] is None
        assert session["energy_wh"] is None
        # A busy second connector can push an unresolved session outside recent history.
        with connect() as conn:
            conn.execute(
                query="INSERT INTO charging_sessions "
                "(id, station_id, connector_id, state, started_at, meter_start_wh, "
                "stopped_at, meter_stop_wh) "
                "SELECT md5(n::text || %s)::uuid, %s, 2, 'completed', now(), 10, now(), 20 "
                "FROM generate_series(1, 101) AS n",
                params=(station_id, station_id),
            )
        recent: httpx.Response = httpx.get(url=f"{base}/stations/{station_id}/sessions")
        assert recent.status_code == 200 and len(recent.json()) == 100
        assert all(item["transaction_id"] != transaction_id for item in recent.json())
        active: httpx.Response = httpx.get(
            url=f"{base}/stations/{station_id}/sessions", params={"state": "active"}
        )
        assert active.status_code == 200
        assert [item["transaction_id"] for item in active.json()] == [transaction_id]
        older: httpx.Response = httpx.get(
            url=f"{base}/stations/{station_id}/sessions",
            params={"before_transaction_id": recent.json()[-1]["transaction_id"]},
        )
        assert older.status_code == 200
        assert [item["transaction_id"] for item in older.json()][-1] == transaction_id
        assert (
            httpx.get(
                url=f"{base}/stations/{station_id}/sessions", params={"state": "invalid"}
            ).status_code
            == 422
        )
        assert (
            httpx.get(
                url=f"{base}/stations/{station_id}/sessions", params={"before_transaction_id": 0}
            ).status_code
            == 422
        )
        all_stations: dict[str, Any] = httpx.get(
            url=f"{base}/stations", params={"limit": 100}
        ).json()
        observed: dict[str, Any] = next(
            item for item in all_stations["stations"] if item["id"] == station_id
        )
        assert observed["connection_state"] == "disconnected"
        assert observed["connectors"][0]["status"] == "Available"
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            process.wait(timeout=10)
        if gateway is not None:
            stop_server(process=gateway)
        if activity_service is not None:
            stop_server(process=activity_service)
        stop_server(process=session_service)


@pytest.mark.parametrize("failure", ["unavailable", "failed", "invalid"])
def test_activity_proxy_reports_upstream_failure(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """The gateway distinguishes a failed connection from a bad upstream response."""

    def handle(request: httpx.Request) -> httpx.Response:
        """Simulate the selected activity service failure."""
        if failure == "unavailable":
            raise httpx.ConnectError("unavailable", request=request)
        if failure == "failed":
            return httpx.Response(status_code=500)
        return httpx.Response(status_code=200, json={"unexpected": "object"})

    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Direct the gateway's client to an isolated transport."""
        return original(transport=httpx.MockTransport(handler=handle), **kwargs)

    monkeypatch.setattr(target=httpx, name="AsyncClient", value=client_factory)
    app: FastAPI = FastAPI()
    app.include_router(router=activity_proxy.router)
    with TestClient(app=app) as client:
        response: httpx.Response = client.get(url=f"/stations/{uuid4()}/activity")
    assert response.status_code == (503 if failure == "unavailable" else 502)


def test_session_history_rejects_invalid_upstream(monkeypatch: pytest.MonkeyPatch) -> None:
    """A malformed session history is reported as an upstream failure."""

    def handle(request: httpx.Request) -> httpx.Response:
        """Return a JSON object where a session list is required."""
        return httpx.Response(status_code=200, json={"unexpected": "object"})

    original: type[httpx.AsyncClient] = httpx.AsyncClient

    def client_factory(**kwargs: Any) -> httpx.AsyncClient:
        """Direct the gateway's client to an isolated transport."""
        return original(transport=httpx.MockTransport(handler=handle), **kwargs)

    monkeypatch.setattr(target=httpx, name="AsyncClient", value=client_factory)
    app: FastAPI = FastAPI()
    app.include_router(router=session_proxy.router)
    with TestClient(app=app) as client:
        response: httpx.Response = client.get(url=f"/stations/{uuid4()}/sessions")
    assert response.status_code == 502
