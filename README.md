# EV charging platform

A Python backend for a small simulated charging-station fleet. An operator can register a station, connect a simulated charger, inspect its last-known status, complete a charging session and query both the authoritative session and a derived station activity history.

The gateway and station registry exchange OCPP 1.6 JSON with the simulator. A separate session service owns charging-session decisions; station and session events flow through RabbitMQ to an activity service. PostgreSQL stores the registry, session data, outboxes and activity projection. The local stack uses Docker Compose; a separate local kind deployment is documented for Kubernetes exploration.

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

Save the returned station `id`. OCPP identities must be unique; choose a new identity or reuse an existing registration if repeating the demo. If you have a database from an earlier version, follow the upgrade steps in [migrations](docs/migrations.md): the current baseline cannot upgrade all historical schemas.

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

## Investigate an interrupted session

Register a station with a new OCPP identity, then run the simulator with that identity:

```sh
docker compose run --rm app python -m app.simulator --ocpp-identity REPLACE_WITH_IDENTITY --session --disconnect-after-start
```

The simulator prints the accepted transaction ID and closes its connection without sending a stop. Use `GET /stations` to discover the station, then use the station, session-history and activity queries above. Once the disconnect and asynchronous events have been processed, the station is `disconnected`, its session remains `active`, and the activity includes the start and disconnect. The last charger-reported connector status may still be `Available`; it is not a live availability guarantee. This controlled disconnect does not establish what happened to a physical charger or resolve an uncertain session.

To demonstrate a different case, where the charger received its transaction ID before going offline and later reports a reading and stop, register a new identity and run:

```sh
docker compose run --rm app python -m app.simulator --ocpp-identity REPLACE_WITH_IDENTITY --session --reconnect-after-offline --hold 0
```

The simulator prints the transaction ID while disconnected, records a reading halfway through a two-second outage and stops at its end, then reconnects and sends both reports. Query the session during the pause to see it remain active, and again after completion to see the 3,500 Wh result. `--offline-seconds` changes the outage duration. The buffer exists only in the simulator's memory, and failed message delivery or a lost response is not automatically retried; see [session design](docs/session-slice.md) for the limits.

### Investigate a lost start response

The following isolated test demonstrates a different failure: a test proxy receives a successful `StartTransaction` response and drops it before the charger sees it. The charger does not learn the transaction ID, although the session is committed. The test uses a disposable schema in the test database, not the demo database:

```sh
docker compose run --build --rm test pytest -q tests/test_lost_response.py
```

For a real investigation, find the station with `GET /stations`, then use its ID to query `GET /stations/REPLACE_WITH_STATION_ID/sessions?state=active`. Compare the candidate session's connector, device-reported start time and starting meter with independent charger records. Query `GET /sessions/REPLACE_WITH_TRANSACTION_ID` for its details, and inspect station connection state and activity for supporting observations. Activity can lag and a disconnect does not establish that charging stopped.

These fields can help identify a candidate; they do not prove that it is the same physical attempt. The session stores the start authorization decision, not the identifier itself. A repeated start currently receives an error while the original session is active and does not recover the lost response. There is no manual resolution endpoint or automatic reconciliation; leave the session active unless a valid stop report is received. A completed or missing session in a query also does not establish a physical outcome without independent evidence.

`GET /stations` returns up to 50 stations by default (maximum 100), ordered by platform UUID. When `next_after` is not null, pass it as `after_id` to get the next page. The listing is not a snapshot, including across pages; observations can change while it is read, and concurrent registrations with UUIDs before the cursor may be missed. Activity and session history are separately queried, and activity can lag. Session history returns up to 100 entries ordered by descending transaction ID; filter with `state=active` or `state=completed`. To continue, pass the last returned transaction ID as `before_transaction_id`; an empty page ends the walk. Activity is limited to 100 recent entries without pagination. An empty activity list does not establish that a station exists; use the station lookup for that. The activity route returns HTTP 503 if the activity service cannot be reached and 502 if it fails or returns invalid data.

## Verify and stop

Run the test suite against the separate test PostgreSQL database and RabbitMQ broker:

```sh
docker compose run --build --rm test
```

Run the Compose-based checks configured in GitHub Actions (the separate Kubernetes smoke check is in the [local Kubernetes guide](docs/kubernetes-local.md)):

```sh
docker compose run --build --rm test sh -c 'ruff check app session_service activity_service common migrations tests && ruff format --check app session_service activity_service common migrations tests && mypy app session_service activity_service common migrations tests && pytest -q'
```

`docker compose down` stops the stack and retains the named PostgreSQL and RabbitMQ volumes. `docker compose down -v` **also deletes** those volumes, including demo data and queued messages. See [local operations](docs/operations.md) and [migrations](docs/migrations.md) before cleanup or upgrades.

## Documentation

| If you want to… | Read |
| --- | --- |
| Understand product scope, components, ownership and message flows | [Current architecture](docs/architecture.md) |
| Run, inspect and troubleshoot the local demo | [Local operations](docs/operations.md) |
| Deploy and exercise the local Kubernetes demo | [Local Kubernetes](docs/kubernetes-local.md) |
| Follow the code from HTTP and OCPP to persistence | [Code walkthrough](docs/code-walkthrough.md) |
| Understand station identity, connection observations and protocol scope | [Station and protocol decisions](docs/first-slice.md) |
| Understand session rules, retries and uncertain outcomes | [Session design](docs/session-slice.md) |
| Understand event delivery, the activity view and its limits | [Station activity](docs/session-activity.md) |
| Understand schema versions and compatibility | [Database migrations](docs/migrations.md) |
| Review the original proposals and longer-term roadmap | [Historical architecture checkpoint](docs/architecture-checkpoint.md) |
