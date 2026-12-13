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

## Tests and cleanup

Run `docker compose run --build --rm test` for tests or use the complete Ruff, formatting, mypy and pytest command in the [README](../README.md). The test profile uses a separate temporary PostgreSQL container and a separate broker; do not point the test service at demo data. The test suite exercises broker redelivery and consumer restart, but does not verify broker restart or loss of broker storage.

`docker compose down` retains the named PostgreSQL and RabbitMQ volumes. For a disposable demo only, `docker compose down -v` also deletes them, including registrations, sessions, event records and queued broker messages. This is irreversible without an appropriate backup. Existing database compatibility and startup migrations are covered in [migrations](migrations.md).
