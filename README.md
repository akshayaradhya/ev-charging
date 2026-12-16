# EV Charging Platform

A Python backend for registering charging stations and recording charging sessions from simulated chargers. Chargers connect over WebSocket using the OCPP communication protocol to report connector status, meter readings, charging session starts and charging session stops. An HTTP API exposes charging station state, charging session history and activity.

## Architecture

- **Gateway** — accepts charger connections and exposes the operator API and charging station registry.
- **Session service** — records charging sessions, meter readings and local tag authorization decisions.
- **Activity service** — builds the station history from the events published by the gateway and session service.

The services share PostgreSQL database and use RabbitMQ message broker to deliver events. The session service stores the current state of each charging session. When the gateway records a connection change or connector status report, or the session service records the start or completion of a charging session, it writes an event to its database outbox in the same transaction.

A publisher process for each service reads its outbox and sends events through RabbitMQ. The activity consumer processes those events into the activity view, which is available through the activity API. Because processing is asynchronous, the activity view may not immediately reflect the latest session state.

```mermaid
flowchart LR
    Operator -->|HTTP| Gateway[Gateway and station registry]
    Simulator[Charger simulator] -->|OCPP 1.6 over WebSocket| Gateway
    Gateway -->|HTTP| Session[Session service]
    Gateway -->|station data and outbox| DB[(PostgreSQL)]
    Session -->|sessions and outbox| DB
    DB --> Publishers[Station and session publishers]
    Publishers -->|AMQP| Broker[RabbitMQ]
    Broker --> Consumer[Activity consumer]
    Consumer -->|activity projection| DB
    Gateway -->|HTTP query| Activity[Activity API]
    Activity --> DB
```

## Overview

### Register a station

```mermaid
sequenceDiagram
    participant O as Operator
    participant G as Gateway
    participant D as PostgreSQL
    O->>G: Register station and connectors
    G->>D: Store registration
    G-->>O: Station ID
```

The operator registers an OCPP identity and one or more connector numbers through the HTTP API. The gateway stores the registration and returns a platform station ID.

### Connect and report status

```mermaid
sequenceDiagram
    participant C as Charger simulator
    participant G as Gateway
    participant D as PostgreSQL
    C->>G: Connect and boot
    G->>D: Record connection and boot
    C->>G: Report connector status
    G->>D: Store status and outbox event
```

The simulator connects with a registered identity, sends a boot notification and reports connector status. The gateway records the connection observation and the last reported status; a status report does not guarantee current physical availability.

### Record a charging session

```mermaid
sequenceDiagram
    participant C as Charger simulator
    participant G as Gateway
    participant S as Session service
    C->>G: Authorize identifier
    G->>S: Check local tag permission
    S-->>G: Current tag state
    G-->>C: Authorization response
    C->>G: Start transaction
    G->>S: Record start and tag decision
    S-->>G: Transaction ID and decision
    G-->>C: Start response
    C->>G: Meter readings and stop
    G->>S: Record readings and completion
```

Before starting, the simulator checks its charging identifier; the session service checks it again when it records the reported start. The simulator then sends meter readings and a stop, and the session service stores the completed session and its energy consumption.

### Inspect station activity

```mermaid
sequenceDiagram
    participant O as Operator
    participant G as Gateway
    participant S as Session service
    participant A as Activity API
    participant D as PostgreSQL
    O->>G: Request a view
    alt Station observation
        G->>D: Query station state
    else Session history
        G->>S: Query sessions
    else Activity history
        G->>A: Query activity
    end
    G-->>O: Return requested view
```

The operator can query the station's last-known observations, authoritative session history and activity through the gateway. Activity is built asynchronously from station and session events and can lag behind the source state.

## Getting started

Prerequisites: Docker and Docker Compose, access to the Docker daemon, `curl`, and the ability to pull images and Python packages. The gateway binds to localhost port 8000; the activity API binds to localhost port 8002. Credentials and unencrypted traffic are for local use only. Initial image builds and downloads can take several minutes.

For a fresh checkout and database:

```sh
docker compose up --build -d
until curl -fsS http://localhost:8000/health/ready >/dev/null 2>&1; do sleep 2; done
```

If the readiness check keeps waiting, press Ctrl+C and inspect `docker compose ps` and `docker compose logs app session`. Once the gateway is ready, register a station and its connector:

```sh
curl -sS -X POST http://localhost:8000/stations \
  -H 'Content-Type: application/json' \
  -d '{"ocpp_identity":"demo-1","connectors":[1]}'
```

Save the returned station `id`. OCPP identities must be unique; if repeating the demo, choose a new identity in the registration command and use the same identity in the simulator command below, or reuse an existing registration with no active session. If you have a database from an earlier version, read [migrations](docs/migrations.md): the current baseline cannot upgrade all historical schemas.

Register the simulator's local charging identifier before starting a session:

```sh
curl -sS -X PUT http://localhost:8000/charging-tags \
  -H 'Content-Type: application/json' \
  -d '{"id_tag":"DEMO","active":true,"expected_version":0}'
```

Version zero creates a tag; if it already exists, read it with `GET /charging-tags?id_tag=DEMO` and use its returned version for an update. Set `active` to `false` to disable it; previously reported sessions can still report readings and stop. Before starting, the simulator sends OCPP `Authorize` and stops if the identifier is unknown or inactive. If a charger nevertheless reports a start with an invalid identifier, the platform records that reported transaction and can process a later stop. Use the simulator's `--id-tag` option to choose another identifier.

Run a simulated charging session:

```sh
docker compose run --rm app python -m app.simulator --ocpp-identity demo-1 --hold 0 --session
```

The simulator connects, boots, reports connector status and prints `Completed transaction: <id>`. It starts at 10,000 Wh, reports 12,000 Wh and stops at 13,500 Wh. Substitute the station UUID and transaction ID into these queries:

```sh
curl -sS http://localhost:8000/stations
curl -sS http://localhost:8000/stations/REPLACE_WITH_STATION_ID
curl -sS http://localhost:8000/sessions/REPLACE_WITH_TRANSACTION_ID
curl -sS http://localhost:8000/stations/REPLACE_WITH_STATION_ID/sessions
curl -sS 'http://localhost:8000/stations/REPLACE_WITH_STATION_ID/sessions?state=active'
curl -sS http://localhost:8000/stations/REPLACE_WITH_STATION_ID/activity
```

The authoritative session reports `energy_wh: 3500`. The activity view asynchronously records connection observations, charger-reported connector status, and session start and completion. It may be incomplete until events are processed and is not an authoritative current-state query. When the simulator disconnects, the last reported connector status remains visible. Interactive API schemas are at `http://localhost:8000/docs` and `http://localhost:8002/docs`.

## Try an interruption

Register a separate station for the interruption so its unresolved session does not prevent the normal demo from running again. For a fresh database:

```sh
curl -sS -X POST http://localhost:8000/stations \
  -H 'Content-Type: application/json' \
  -d '{"ocpp_identity":"demo-interrupted-1","connectors":[1]}'
```

Save this station's `id`. If repeating the interruption example, register a new identity and use that same identity in the simulator command. Run:

```sh
docker compose run --rm app python -m app.simulator --ocpp-identity demo-interrupted-1 --session --disconnect-after-start
```

The simulator prints the accepted transaction ID and closes its connection without sending a stop. Substitute the interrupted station's UUID into these queries:

```sh
curl -sS http://localhost:8000/stations/REPLACE_WITH_STATION_ID
curl -sS 'http://localhost:8000/stations/REPLACE_WITH_STATION_ID/sessions?state=active'
curl -sS http://localhost:8000/stations/REPLACE_WITH_STATION_ID/activity
```

Once the disconnect and asynchronous events have been processed, the station is `disconnected`, its session remains `active`, and the activity includes the start and disconnect. The last charger-reported connector status may still be `Available`; it is not a live availability guarantee. This controlled disconnect does not establish what happened to a physical charger or resolve an uncertain session.

For the offline reconnect and lost-response scenarios, see [local operations](docs/operations.md).

## Current scope

The platform is intended for local use with simulated chargers. It implements a subset of OCPP 1.6; interoperability with independent chargers has not been verified. The APIs and charger connections do not provide production authentication or transport encryption, and the gateway supports one process. Services share a database but use separate local roles for their service-owned tables.

Tag authorization is simulated. A disconnect or lost response can leave a session unresolved; the platform does not automatically reconcile the physical outcome. A last-known station observation is not a guarantee of physical availability.

## Tests and cleanup

Tests cover session persistence, internal retries, event processing and selected interruption scenarios. Run them against the separate test PostgreSQL database and RabbitMQ broker:

```sh
docker compose run --build --rm test
```

Run the Compose-based checks configured in GitHub Actions (the separate Kubernetes smoke check is in the [local Kubernetes guide](docs/kubernetes-local.md)):

```sh
docker compose run --build --rm test sh -c 'ruff check app session_service activity_service common migrations tests && ruff format --check app session_service activity_service common migrations tests && mypy app session_service activity_service common migrations tests && pytest -q'
```

`docker compose down` stops the stack and retains the named PostgreSQL and RabbitMQ volumes. `docker compose down -v` **also deletes** those volumes, including demo data and queued messages. See [local operations](docs/operations.md) and [migrations](docs/migrations.md) before cleanup or upgrades.

## Documentation

- [Architecture](docs/architecture.md) — services, data ownership and message flows.
- [Session design](docs/session-slice.md) — session rules, retries and uncertain outcomes.
- [Station activity](docs/session-activity.md) — events, delivery and projection behavior.
- [Local operations](docs/operations.md) — inspection, troubleshooting and additional scenarios.
- [Code walkthrough](docs/code-walkthrough.md) — follow the application from protocol and HTTP to persistence.
- [Local Kubernetes](docs/kubernetes-local.md) — optional deployment walkthrough.
- [Database migrations](docs/migrations.md) — schema versions and compatibility.
