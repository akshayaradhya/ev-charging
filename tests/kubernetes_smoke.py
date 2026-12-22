"""Exercise the deployed local Kubernetes workflow from inside the gateway Pod."""

import argparse
import json
import socket
import subprocess
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

BASE: str = "http://app:8000"


def request(path: str, data: dict[str, Any] | None = None) -> Any:
    """Read or submit JSON through the HTTP API."""
    payload: bytes | None = json.dumps(data).encode() if data is not None else None
    headers: dict[str, str] = {"Content-Type": "application/json"} if data is not None else {}
    with urlopen(Request(url=f"{BASE}{path}", data=payload, headers=headers), timeout=10) as reply:
        result: Any = json.load(fp=reply)
    return result


def wait_for_gateway() -> None:
    """Wait for the gateway Service to accept requests after its Pod is ready."""
    deadline: float = time.monotonic() + 60
    while True:
        try:
            request(path="/health/ready")
            return
        except (HTTPError, URLError) as exc:
            if isinstance(exc, HTTPError) and exc.code != 503:
                raise
            if time.monotonic() >= deadline:
                raise TimeoutError("gateway Service did not become ready") from exc
        time.sleep(1)


def wait_for_activity(station_id: str, completed: bool) -> None:
    """Wait for the asynchronous projection and the recorded socket close."""
    required: set[str] = {
        "station.connected",
        "station.disconnected",
        "connector.status_reported",
        "session.started",
    }
    if completed:
        required.add("session.completed")
    deadline: float = time.monotonic() + 120
    observed: set[str] = set()
    connection_state: str = "unknown"
    while time.monotonic() < deadline:
        try:
            station: dict[str, Any] = request(path=f"/stations/{station_id}")
            activity: list[dict[str, Any]] = request(path=f"/stations/{station_id}/activity")
            connection_state = station["connection_state"]
            observed = {item["event_type"] for item in activity}
            if connection_state == "disconnected" and required <= observed:
                if not completed and "session.completed" in observed:
                    raise AssertionError("disconnected session unexpectedly completed")
                return
        except HTTPError as exc:
            if exc.code not in (502, 503):
                raise
        except URLError:
            pass
        time.sleep(1)
    raise AssertionError(f"activity timeout: connection={connection_state}, events={observed}")


def run_session(interrupted: bool) -> int:
    """Run one simulator and verify the corresponding session and activity."""
    identity: str = f"smoke-{uuid4().hex}"
    registration: dict[str, Any] = request(
        path="/stations", data={"ocpp_identity": identity, "connectors": [1]}
    )
    station_id: str = registration["id"]
    command: list[str] = [
        "python",
        "-m",
        "app.simulator",
        "--url",
        "ws://app:8000/ocpp",
        "--ocpp-identity",
        identity,
        "--hold",
        "0",
        "--session",
    ]
    if interrupted:
        command.append("--disconnect-after-start")
    subprocess.run(args=command, check=True, timeout=90)
    sessions: list[dict[str, Any]] = request(path=f"/stations/{station_id}/sessions")
    if len(sessions) != 1:
        raise AssertionError(f"expected one session, got {sessions}")
    session: dict[str, Any] = sessions[0]
    expected_state: str = "active" if interrupted else "completed"
    if session["state"] != expected_state:
        raise AssertionError(f"expected {expected_state}, got {session}")
    if not interrupted and session["energy_wh"] != 3500:
        raise AssertionError(f"unexpected energy: {session}")
    wait_for_activity(station_id=station_id, completed=not interrupted)
    transaction_id: int = session["transaction_id"]
    print(f"Verified {expected_state} session {transaction_id} and its activity", flush=True)
    return transaction_id


def verify_completed(transaction_id: int) -> None:
    """Verify a committed session after the session service is restarted."""
    deadline: float = time.monotonic() + 60
    while True:
        try:
            session: dict[str, Any] = request(path=f"/sessions/{transaction_id}")
            break
        except HTTPError as exc:
            if exc.code not in (502, 503) or time.monotonic() >= deadline:
                raise
        except URLError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(1)
    if session["state"] != "completed" or session["energy_wh"] != 3500:
        raise AssertionError(f"completed session did not survive restart: {session}")
    print(f"Verified session {transaction_id} after service restart", flush=True)


def verify_gateway_dns() -> None:
    """Check that the StatefulSet Pod name resolves to the running gateway Pod."""
    pod_ip: str = socket.gethostbyname(socket.gethostname())
    deadline: float = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            if socket.gethostbyname("app-0.app-headless") == pod_ip:
                return
        except socket.gaierror:
            pass
        time.sleep(1)
    raise AssertionError(f"headless Pod DNS did not resolve to gateway IP {pod_ip}")


def main() -> None:
    """Verify Pod DNS and both workflows, or check a session after restart."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-transaction", type=int)
    args: argparse.Namespace = parser.parse_args()
    if args.verify_transaction is not None:
        verify_completed(transaction_id=args.verify_transaction)
        return
    wait_for_gateway()
    try:
        existing: dict[str, Any] = request(path="/charging-tags?id_tag=DEMO")
        version: int = existing["version"]
    except HTTPError as exc:
        if exc.code != 404:
            raise
        version = 0
    payload: bytes = json.dumps(
        {"id_tag": "DEMO", "active": True, "expected_version": version}
    ).encode()
    with urlopen(
        Request(
            url=f"{BASE}/charging-tags",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="PUT",
        ),
        timeout=10,
    ) as reply:
        if reply.status != 200:
            raise AssertionError(f"could not activate demo tag: {reply.status}")
    verify_gateway_dns()
    print("Verified gateway Pod DNS through the headless Service", flush=True)
    completed_id: int = run_session(interrupted=False)
    run_session(interrupted=True)
    print(f"COMPLETED_TRANSACTION={completed_id}", flush=True)


if __name__ == "__main__":
    main()
