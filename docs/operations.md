# Local operations

This guide covers the Docker Compose demo. It is not a production deployment or a cloud runbook. For the complete start-to-session example see the [README](../README.md).

## Services and endpoints

`docker compose up --build -d` starts PostgreSQL, RabbitMQ, the operator API/OCPP gateway, the session service, the activity API and consumer, and one publisher for each producer. The gateway listens on `127.0.0.1:8000`; the activity API listens on `127.0.0.1:8002`. The internal session API is available to other Compose services at `session:8001`. The gateway requires the session service to be ready at startup. Publishers and the consumer retry after broker or connection failures; this does not establish a bound on catch-up time.

| Task | Command |
| --- | --- |
| Check service states | `docker compose ps` |
| Follow gateway and session logs | `docker compose logs -f app session` |
| Follow event processing | `docker compose logs -f publisher station-publisher activity-consumer` |
| Stop running services, retain named volumes | `docker compose down` |

Interactive API schemas are at `http://localhost:8000/docs` and `http://localhost:8002/docs`. The activity endpoint may return an empty or incomplete list while events are pending; inspect its response again after processing. A recorded status is a last-known report, not a current availability guarantee.

## Inspect a session and station

After registering a station and running the simulator's `--session` example from the README, use the returned station UUID and printed transaction ID:

```sh
curl -sS http://localhost:8000/stations
curl -sS http://localhost:8000/stations/REPLACE_WITH_STATION_ID
curl -sS http://localhost:8000/sessions/REPLACE_WITH_TRANSACTION_ID
curl -sS 'http://localhost:8000/stations/REPLACE_WITH_STATION_ID/sessions?state=active'
curl -sS http://localhost:8000/stations/REPLACE_WITH_STATION_ID/activity
```

The session query is authoritative for accepted session state and readings. Station session history supports `state=active` and `state=completed` filters; to walk older results, pass the last transaction ID from a page as `before_transaction_id`. Each page has at most 100 entries in descending transaction-ID order, and an empty page ends the walk. The activity query is a derived history of connection observations, charger status reports, and session start and completion events. Ordering and retention limits are described in [station activity](session-activity.md). A disconnection does not stop a session; the simulator and platform do not automatically reconcile every uncertain physical outcome.

To exercise an interruption, use `--session --disconnect-after-start` with a registered simulator identity, then inspect its station, recent sessions and activity using the queries above. The simulator closes the socket after an accepted start, without sending a stop; the resulting active session requires human investigation, and no final physical meter reading is inferred. The activity proxy may lag and returns 503 for a connection failure or 502 for an upstream error or invalid response. The station list uses UUID cursor pagination, not a point-in-time snapshot; observations can change during a read and concurrent registrations before a cursor may be missed. An empty activity list does not establish that a station exists.

## Additional scenarios

To demonstrate a different case, where the charger received its transaction ID before going offline and later reports a reading and stop, register a new identity and run:

```sh
docker compose run --rm app python -m app.simulator --ocpp-identity REPLACE_WITH_IDENTITY --session --reconnect-after-offline --hold 0
```

The simulator prints the transaction ID while disconnected, records a reading halfway through a two-second outage and stops at its end, then reconnects and sends both reports. Query the session during the pause to see it remain active, and again after completion to see the 3,500 Wh result. `--offline-seconds` changes the outage duration. The buffer exists only in the simulator's memory, and failed message delivery or a lost response is not automatically retried; see [session design](session-slice.md) for the limits.

### Investigate a lost start response

The following isolated test demonstrates a different failure: a test proxy receives a successful `StartTransaction` response and drops it before the charger sees it. The charger does not learn the transaction ID, although the session is committed. The test uses a disposable schema in the test database, not the demo database:

```sh
docker compose run --build --rm test pytest -q tests/test_lost_response.py
```

For a real investigation, find the station with `GET /stations`, then use its ID to query `GET /stations/REPLACE_WITH_STATION_ID/sessions?state=active`. Compare the candidate session's connector, device-reported start time and starting meter with independent charger records. Query `GET /sessions/REPLACE_WITH_TRANSACTION_ID` for its details, and inspect station connection state and activity for supporting observations. Activity can lag and a disconnect does not establish that charging stopped.

These fields can help identify a candidate; they do not prove that it is the same physical attempt. The session stores the start authorization decision, not the identifier itself. A repeated start currently receives an error while the original session is active and does not recover the lost response. There is no manual resolution endpoint or automatic reconciliation; leave the session active unless a valid stop report is received. A completed or missing session in a query also does not establish a physical outcome without independent evidence.

`GET /stations` returns up to 50 stations by default (maximum 100), ordered by platform UUID. When `next_after` is not null, pass it as `after_id` to get the next page. The listing is not a snapshot, including across pages; observations can change while it is read, and concurrent registrations with UUIDs before the cursor may be missed. Activity and session history are separately queried, and activity can lag. Session history returns up to 100 entries ordered by descending transaction ID; filter with `state=active` or `state=completed`. To continue, pass the last returned transaction ID as `before_transaction_id`; an empty page ends the walk. Activity is limited to 100 recent entries without pagination. An empty activity list does not establish that a station exists; use the station lookup for that. The activity route returns HTTP 503 if the activity service cannot be reached and 502 if it fails or returns invalid data.

## Application logs

Application-owned events are JSON lines on standard error, with UTC `timestamp`, `level`, `service` and `event` fields. Context is included only where available. For an interrupted session, run the README simulator with `--session --disconnect-after-start`, then inspect:

```sh
docker compose logs --no-log-prefix app session publisher station-publisher activity-consumer
```

Find `station.disconnected` by station UUID, and `session.request_succeeded` by transaction ID. Its `operation_id` also appears in the session service's `session.operation_succeeded` and the activity consumer's session event. The publisher's `outbox.broker_confirmed` and the consumer's `activity.persisted` share an `event_id`. A publisher confirmation precedes its database commit, so a confirmation can occur again; `activity.persisted` includes already-recorded deliveries and occurs before the acknowledgement is sent. Neither proves end-to-end delivery on its own. An `outcome_unknown` means the gateway could not establish the result of its internal attempts and the session decision may still have committed.

An operation ID identifies one gateway call and its internal retries, not a physical action or a charger retry after a reconnect. Event IDs identify individual outbox events across redeliveries. Application events do not include raw OCPP messages, request payloads, connection URLs, credentials or charger-supplied identities; exception messages and stack traces are omitted from these events. Verbose protocol, HTTP client and server access logging is suppressed at INFO, but third-party warnings and external infrastructure logs have their own formats and data policies. These logs are local diagnostic output, not a durable audit trail or a replacement for monitoring.

## Inspect invalid activity events

The consumer logs `activity.invalid_event_quarantined` after the broker confirms a copy of an invalid event. Check the quarantine queue's message count with:

```sh
docker compose exec rabbitmq rabbitmqctl list_queues -p / name messages_ready messages_unacknowledged
```

The queue is named `session_activity_invalid_v1`. Its message bodies can be investigated with an AMQP client. Quarantined events are absent from the activity view. Inspecting or consuming queue messages can change or remove them, depending on the client and acknowledgement settings.

## Tests and cleanup

Run `docker compose run --build --rm test` for tests or use the complete Ruff, formatting, mypy and pytest command in the [README](../README.md). The test profile uses a separate temporary PostgreSQL container and a separate broker; do not point the test service at demo data. The test suite exercises broker redelivery and consumer restart, but does not verify broker restart or loss of broker storage.

`docker compose down` retains the named PostgreSQL and RabbitMQ volumes. For a disposable demo only, `docker compose down -v` also deletes them, including registrations, sessions, event records and queued broker messages. This is irreversible without an appropriate backup. Existing database compatibility and startup migrations are covered in [migrations](migrations.md).
