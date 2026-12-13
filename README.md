# EV charging platform

A Python backend for a small simulated charging-station fleet. An operator can register a station, connect a simulated charger, inspect its last-known status, complete a charging session and query both the authoritative session and a derived station activity history.

The gateway and station registry exchange OCPP 1.6 JSON with the simulator. A separate session service owns charging-session decisions; station and session events flow through RabbitMQ to an activity service. PostgreSQL stores the registry, session data, outboxes and activity projection. The local stack uses Docker Compose.

This is a portfolio project and local demo. It does not provide production authentication or encryption, independent physical-charger interoperability, a multi-replica gateway, cloud deployment, billing or automatic reconciliation of uncertain charger outcomes. Last-known observations do not guarantee current physical availability.

## Run the demo

Prerequisites: Docker and Docker Compose, access to the Docker daemon, and the ability to pull images and Python packages. The gateway binds to localhost port 8000; the activity API binds to localhost port 8002. Credentials and unencrypted traffic are for local use only.

For a fresh checkout and database:

```sh
docker compose up --build -d
curl -sS -X POST http://localhost:8000/stations \
  -H 'Content-Type: application/json' \
  -d '{"ocpp_identity":"demo-1","connectors":[1]}'
```

Save the returned station `id`. OCPP identities must be unique; choose a new identity or reuse an existing registration if repeating the demo. If you have a database from an earlier version, read [migrations](docs/migrations.md): the current baseline cannot upgrade all historical schemas.

Run a simulated charging session:

```sh
docker compose run --rm app python -m app.simulator --ocpp-identity demo-1 --hold 0 --session
```

The simulator connects, boots, reports connector status and prints `Completed transaction: <id>`. It starts at 10,000 Wh, reports 12,000 Wh and stops at 13,500 Wh. Substitute the station UUID and transaction ID into these queries:

```sh
curl -sS http://localhost:8000/stations/REPLACE_WITH_STATION_ID
curl -sS http://localhost:8000/sessions/REPLACE_WITH_TRANSACTION_ID
curl -sS http://localhost:8000/stations/REPLACE_WITH_STATION_ID/sessions
curl -sS http://localhost:8002/stations/REPLACE_WITH_STATION_ID/activity
```

The authoritative session reports `energy_wh: 3500`. The activity view asynchronously records connection observations, charger-reported connector status, and session start and completion. It may be incomplete until events are processed and is not an authoritative current-state query. When the simulator disconnects, the last reported connector status remains visible. Interactive API schemas are at `http://localhost:8000/docs` and `http://localhost:8002/docs`.

## Verify and stop

Run the test suite against the separate test PostgreSQL database and RabbitMQ broker:

```sh
docker compose run --build --rm test
```

Run the complete checks configured in GitHub Actions:

```sh
docker compose run --build --rm test sh -c 'ruff check app session_service activity_service common migrations tests && ruff format --check app session_service activity_service common migrations tests && mypy app session_service activity_service common migrations tests && pytest -q'
```

`docker compose down` stops the stack and retains the named PostgreSQL and RabbitMQ volumes. `docker compose down -v` **also deletes** those volumes, including demo data and queued messages. See [local operations](docs/operations.md) and [migrations](docs/migrations.md) before cleanup or upgrades.

## Documentation

| If you want to… | Read |
| --- | --- |
| Understand product scope, components, ownership and message flows | [Current architecture](docs/architecture.md) |
| Run, inspect and troubleshoot the local demo | [Local operations](docs/operations.md) |
| Follow the code from HTTP and OCPP to persistence | [Code walkthrough](docs/code-walkthrough.md) |
| Understand station identity, connection observations and protocol scope | [Station and protocol decisions](docs/first-slice.md) |
| Understand session rules, retries and uncertain outcomes | [Session design](docs/session-slice.md) |
| Understand event delivery, the activity view and its limits | [Station activity](docs/session-activity.md) |
| Understand schema versions and compatibility | [Database migrations](docs/migrations.md) |
| Review the original proposals and longer-term roadmap | [Historical architecture checkpoint](docs/architecture-checkpoint.md) |
