# Understanding the first slice

The application is one Python process with two entry points: an operator HTTP API and an OCPP WebSocket endpoint. PostgreSQL stores the station registry and last-known observations. A separate simulator acts as a charger. The API and gateway currently live in the same process; a separate session service now owns charging transactions; see [session design](session-slice.md).

```mermaid
sequenceDiagram
    participant Operator
    participant API as Application: HTTP and OCPP
    participant DB as PostgreSQL
    participant Charger as Charger simulator
    Operator->>API: POST /stations (identity, connectors)
    API->>DB: Commit station and connectors
    API-->>Operator: Station UUID
    Charger->>API: WebSocket /ocpp/{identity}, ocpp1.6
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

1. **`app/main.py`: `Registration`, `register` and `station`.** `POST /stations` validates the identity and connector numbers, creates a UUID and writes the station and connectors in one database transaction. `GET /stations/{station_id}` reads the registry and the latest stored observations. The Pydantic response models document what the operator receives.
2. **`app/main.py`: `ocpp` and `Charger`.** The WebSocket endpoint checks the subprotocol and registered identity, rejects a second connection in the same process, and records the connection. `SocketAdapter` bridges FastAPI's WebSocket interface to the OCPP library. The library dispatches incoming messages to the decorated `boot` and `status` methods. These methods store each observation before returning an acknowledgement.
3. **`app/db.py`.** `connect` opens a PostgreSQL connection, and `initialize` applies station migrations and reconciles connections at application startup. The connection context commits on success and rolls back on an exception. Initialization also marks a previously connected station as unknown: a new process cannot know whether the old socket is still live.
4. **`app/simulator.py`: `run`.** The simulator connects, starts a reader task to receive OCPP responses, sends boot, then reports its connector available. It holds the socket open for the requested duration. Cancelling the reader in `finally` ensures it is cleaned up on exit.
5. **`tests/test_end_to_end.py`.** This starts the application against a separate PostgreSQL instance and exercises registration, rejection cases, boot, status, disconnect and restart. `compose.yaml` defines the application database and the isolated temporary test database.

## Reading the state

`identity` is the charger-supplied OCPP identity; `id` is the platform UUID. A station may have multiple positive connector numbers. Connection state records the last transport observation, while connector status is the last report from the charger. `device_timestamp` comes from the charger when provided; `received_at` is set by the platform. Neither proves the charger is currently available, especially after disconnect or a crash.

In OCPP 1.6, `StatusNotification.errorCode` is a string enum. `NoError` is the defined value meaning that the charger reported no error; it is not the number `0`. The simulator uses the library's `ChargePointErrorCode.no_error` constant, which serializes to `"NoError"`. Connector ID `0` is a different concept: it refers to station-wide status and is outside this slice's supported status handling.

Python annotations describe expected types for a reader and a static checker; they do not validate external data by themselves. Pydantic validates API requests and responses, and the OCPP library validates its protocol messages. The OCPP package has no published type annotations, so mypy cannot check all calls or infer all values at that boundary. The explicit `Any` annotations and targeted ignores identify those limitations. This is not a claim of complete runtime type safety.

For the supported subset, operational assumptions and the limitations of this local demo, see [first-slice decisions](first-slice.md).
