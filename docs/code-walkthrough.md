# Understanding the first slice

The gateway application is one Python process with an operator HTTP API and an OCPP WebSocket endpoint. The session and activity services and their event publishers and consumer run as separate processes. PostgreSQL stores the station registry and last-known observations. A separate simulator acts as a charger. The API and gateway currently live in the same process; a separate session service now owns charging transactions; see [session design](session-slice.md).

```mermaid
sequenceDiagram
    participant Operator
    participant API as Application: HTTP and OCPP
    participant DB as PostgreSQL
    participant Charger as Charger simulator
    Operator->>API: POST /stations (ocpp_identity, connectors)
    API->>DB: Commit station and connectors
    API-->>Operator: Station UUID
    Charger->>API: WebSocket /ocpp/{ocpp_identity}, ocpp1.6
    API->>DB: Check identity; record connected
    Charger->>API: BootNotification
    API->>DB: Record boot time
    API-->>Charger: Accepted
    Charger->>API: StatusNotification (Available, NoError)
    API->>DB: Record connector status and receipt time
    API-->>Charger: StatusNotification response
    Operator->>API: GET /stations/{uuid}
    API->>DB: Read registration and latest observations
    API-->>Operator: Station and connector state
```

## Where to start reading

1. **`app/main.py` and `app/stations/`.** The entry point assembles the routers and initializes storage. `app/stations/models.py` defines the operator contracts; `app/stations/api.py` validates and handles registration and observation requests. `app/stations/repository.py` contains the station queries, including registration of the station and its connectors in one transaction.
2. **`app/ocpp/transport.py` and `app/ocpp/charger.py`.** The WebSocket endpoint checks the subprotocol and registered identity, rejects a second connection in the same process, and records the connection. `SocketAdapter` bridges FastAPI's WebSocket interface to the OCPP library. The library dispatches incoming messages to the decorated `Charger` methods, which store observations before acknowledging them. Boot messages require vendor and model fields; the library validates them, but this slice does not store them.
3. **`common/db.py` and `app/db.py`.** The shared `connect` helper opens a PostgreSQL connection; the station-specific `initialize` applies station migrations and reconciles connections at application startup. The connection context commits on success and rolls back on an exception. Initialization also marks a previously connected station as unknown: a new process cannot know whether the old socket is still live.
4. **`app/simulator.py`: `run`.** The simulator connects, starts a reader task to receive OCPP responses, sends boot, then reports its connector available. It holds the socket open for the requested duration. Cancelling the reader in `finally` ensures it is cleaned up on exit.
5. **`tests/test_end_to_end.py`.** This starts the application against a separate PostgreSQL instance and exercises registration, rejection cases, boot, status, disconnect and restart. `compose.yaml` defines the application database and the isolated temporary test database.

For charging sessions, `app/sessions/client.py` sends gateway operations to the session service and `app/sessions/api.py` proxies operator queries. `session_service/main.py` assembles the application, `session_service/api.py` defines its routes, and `session_service/service.py` makes the transaction decisions. `session_service/repository.py` contains shared session queries, `session_service/models.py` defines request and response contracts, and `session_service/operations.py` handles idempotent writes. The packages group code around existing responsibilities; a separate domain layer can be introduced when there are domain rules that benefit from it.

The activity service follows a similar structure: `activity_service/main.py` initializes the application, `api.py` defines the read endpoint, `models.py` defines its response, and `repository.py` owns the projection queries and writes. `consumer.py` validates broker events and acknowledges them only after the repository commits. `session_service/publisher.py` and `app/stations/publisher.py` publish their respective outboxes; see [session activity](session-activity.md) for delivery limits.

## Reading the state

`ocpp_identity` is the charger-supplied OCPP identity; `id` is the platform UUID. A station may have multiple positive connector numbers. Connection state records the last transport observation, while connector status is the last report from the charger. `device_timestamp` comes from the charger when provided; `received_at` is set by the platform. Neither proves the charger is currently available, especially after disconnect or a crash.

In OCPP 1.6, `StatusNotification.errorCode` is a string enum. `NoError` is the defined value meaning that the charger reported no error; it is not the number `0`. The simulator uses the library's `ChargePointErrorCode.no_error` constant, which serializes to `"NoError"`. Connector ID `0` is a different concept: it refers to station-wide status and is outside this slice's supported status handling.

Python annotations describe expected types for a reader and a static checker; they do not validate external data by themselves. Pydantic validates API requests and responses, and the OCPP library validates its protocol messages. The OCPP package has no published type annotations, so mypy cannot check all calls or infer all values at that boundary. The explicit `Any` annotations and targeted ignores identify those limitations. This is not a claim of complete runtime type safety.

For the supported subset, operational assumptions and the limitations of this local demo, see [first-slice decisions](first-slice.md).
