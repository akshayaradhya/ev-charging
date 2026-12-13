# EV charging platform

A Python charging-station management backend with a persisted charging-session slice. An operator registers a station and connectors, a simulated charger boots and reports connector status over OCPP 1.6 JSON, and the operator can query the last observations. PostgreSQL persists registration and observations. [Architecture checkpoint](docs/architecture-checkpoint.md) records the broader, still-proposed roadmap; [slice decisions](docs/first-slice.md) describe the implementation and its limitations.

For a guided tour of the code, the message sequence and how the pieces fit together, see [Understanding the first slice](docs/code-walkthrough.md).

## Run locally

Prerequisites: Docker and Docker Compose, with access to the Docker daemon and the ability to pull images and Python packages. The API binds to localhost port 8000. Demo credentials and unencrypted traffic are for local use only.

This baseline requires a fresh database. If you have an existing database from an earlier version, see [database migrations](docs/migrations.md) before starting; it will not be upgraded automatically.

```sh
docker compose up --build -d
curl -sS -X POST http://localhost:8000/stations \
  -H 'Content-Type: application/json' \
  -d '{"ocpp_identity":"demo-1","connectors":[1]}'
```

Save the returned `id`, then start the simulator in another terminal (it remains connected for 30 seconds by default):

```sh
docker compose run --rm app python -m app.simulator --ocpp-identity demo-1 --hold 30
curl -sS http://localhost:8000/stations/REPLACE_WITH_ID
```

While connected the response contains `connection_state: connected`, `boot_at`, and a connector with `status: Available` and `received_at`. After disconnect the last status remains, and connection state becomes `disconnected`. Interactive API documentation is at http://localhost:8000/docs. Identity must be unique; repeat the demo with a new identity or use the existing ID.

Station lookups return HTTP 422 for a malformed station UUID and 404 for a valid UUID that is not registered. The session service readiness endpoint (`GET /health/ready`) returns HTTP 503 when its database cannot be reached.

Run the end-to-end test, including an application restart, against a real PostgreSQL container:

```sh
docker compose run --build --rm test
```

Run the same static checks and tests configured in GitHub Actions:

```sh
docker compose run --build --rm test sh -c 'ruff check app session_service activity_service common migrations tests && ruff format --check app session_service activity_service common migrations tests && mypy app session_service activity_service common migrations tests && pytest -q'
```

Ruff checks style and common errors; mypy checks the application and tests in strict mode. The OCPP dependency does not publish type information, so calls and decorators at that boundary cannot be checked fully; the narrow exceptions are marked in the code. Type annotations do not replace runtime validation: the API uses Pydantic models for request and response validation. The API schemas and field descriptions are also available at `/docs`.

The test uses a separate temporary PostgreSQL database and broker, so it does not change demo data or messages. Stop the stack with `docker compose down`; the demo's named PostgreSQL and RabbitMQ volumes remain. `docker compose down -v` also deletes all locally stored demo data and broker messages.

This increment does not implement production authentication, encryption, cloud deployment, multiple gateway replicas, or full OCPP conformance. A timestamped report is last known, not a guarantee of present physical availability.

## Run a charging session

With the stack running and `demo-1` registered as above, run the simulator with a session:

```sh
docker compose run --rm app python -m app.simulator --ocpp-identity demo-1 --hold 0 --session
```

It prints `Completed transaction: <id>`. Query that transaction through the operator API:

```sh
curl -sS http://localhost:8000/sessions/REPLACE_WITH_TRANSACTION_ID
```

The session starts at 10,000 Wh, reports 12,000 Wh and stops at 13,500 Wh, so the result is 3,500 Wh. The session service owns session and meter tables and is called synchronously by the gateway; both services currently share one PostgreSQL server and demo credentials. See [session design](docs/session-slice.md) for the supported protocol, retry limitations and validation rules.

You can also query the 100 most recent sessions for a station at `GET /stations/{station_id}/sessions`.

Station connection observations, charger-reported connector status, and session start and completion events are published asynchronously to a separate activity view. Query `curl -sS http://localhost:8002/stations/REPLACE_WITH_ID/activity` after running a session. Entries may be delayed; the authoritative session remains available through the session API. See [session activity](docs/session-activity.md) for delivery and recovery limits.

Internal gateway-to-session writes retry once with a transactionally stored operation ID; this does not identify a charger retry after a lost OCPP response. See [session design](docs/session-slice.md) for the recovery boundary.
