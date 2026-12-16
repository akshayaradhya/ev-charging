# Architecture

This document describes the implemented local system. The [architecture checkpoint](architecture-checkpoint.md) is an earlier proposal and roadmap, not a description of what is deployed. For a reproducible walkthrough, start with the [README](../README.md).

## Product and scope

The intended product helps an operator manage charging stations and inspect charging activity. Today an operator can register a station and connectors, observe the last-known connection and charger reports, and inspect a completed or active charging session and a station activity history. A Python simulator stands in for a physical charger.

The architecture offers a paginated station listing and an interruption investigation example, but does not yet offer a workflow to resolve uncertain sessions, a UI, real charger authorization, billing, a verified cloud capability, or an independent interoperability test. The current deployment is a local demo, not a production charging system. Proposed work and open questions remain in the [checkpoint](architecture-checkpoint.md).

## System context and responsibilities

```mermaid
flowchart LR
    Operator[Operator] -->|HTTP :8000| Gateway[Operator API and OCPP gateway]
    Gateway -->|HTTP activity query| ActivityAPI[Activity API]
    Operator -->|HTTP :8002 optional| ActivityAPI
    Simulator[Charger simulator] -->|OCPP 1.6 JSON over WebSocket| Gateway
    Gateway -->|HTTP decisions and queries| Session[Session service]
    Gateway -->|station observations and outbox| DB[(PostgreSQL)]
    Session -->|sessions and outbox| DB
    DB -->|pending events| Publisher[Station and session publishers]
    Publisher -->|AMQP| Broker[RabbitMQ queue]
    Broker -->|AMQP| Consumer[Activity consumer]
    Consumer -->|activity projection| DB
    ActivityAPI -->|query projection| DB
```

The gateway and station registry run in the same Python application. The session API, activity API, two publisher processes and activity consumer run as separate processes under Compose and in the local Kubernetes manifests. Both publishers use the shared publisher implementation but read only their respective outboxes. The services share one PostgreSQL database but use separate local roles for their service-owned tables. The corresponding publisher and activity consumer use their service role; credentials and setup are for local use only.

| Component | Responsibility | Important boundary |
| --- | --- | --- |
| Gateway and station registry | Registration, OCPP connections, protocol translation and latest station and connector observations. | A connection is a transport observation; a connector status is a device report. Neither alone guarantees physical availability. |
| Session service | Local charging-tag permissions, authoritative session lifecycle, transaction ID, meter readings and energy calculation. | The gateway requests a decision over HTTP and responds after the session transaction commits. |
| Activity service | Consume published observations and session events into a queryable station history. | This derived view can lag and is not the authoritative session or live connection state. |
| Simulator | Send supported charger messages and demonstrate a charging session. | It shares the gateway's OCPP library; a successful demo is not independent interoperability evidence. |
| PostgreSQL and RabbitMQ | Store service-owned data and outboxes; transport events to the activity consumer. | A broker confirmation and an activity database commit are different outcomes. |

## One charging session

```mermaid
sequenceDiagram
    participant O as Operator
    participant C as Charger simulator
    participant G as Gateway and registry
    participant S as Session service
    participant D as PostgreSQL
    O->>G: Register station and connectors
    G->>D: Commit registration
    C->>G: Connect, boot, report status
    G->>D: Commit observations and station outbox events
    C->>G: StartTransaction
    G->>S: Start request with internal operation ID
    S->>D: Commit session, operation record and outbox event
    S-->>G: Transaction ID
    G-->>C: Start response
    C->>G: MeterValues and StopTransaction
    G->>S: Submit readings and stop
    S->>D: Commit accepted readings and completed session
    S-->>G: Committed result
    G-->>C: Protocol response
    O->>G: Query session
    G->>S: Query authoritative session
    S-->>G: Session, readings and energy
    G-->>O: Session response
```

The diagram omits the activity projection for readability; that path is shown below. See [session design](session-slice.md) for accepted meter values, retry boundaries and unresolved outcomes.

## Event delivery and the activity view

```mermaid
flowchart LR
    Decision[Session decision or station observation] --> Tx[Commit state and outbox event in one transaction]
    Tx --> Pending[Pending outbox row]
    Pending --> Pub[Owner's publisher]
    Pub -->|persistent message and publisher confirm| Queue[Durable RabbitMQ queue]
    Pub -->|mark published after confirmation| Pending
    Queue --> Consumer[Activity consumer]
    Consumer -->|commit event ID and activity| View[(Activity projection)]
    Consumer -->|ack after commit| Queue
    View --> API[Station activity API]
```

A failure after confirmation but before the outbox update commits can cause duplicate publication. The consumer stores the event ID with the activity entry and ignores duplicate IDs. Failures, limitations and tested recovery scenarios are detailed in [station activity](session-activity.md).

The timeline is ordered by when the activity service recorded each event, not necessarily by when the physical action happened. A charger-provided timestamp is kept separately from the platform observation time. An event may be delayed, a crash may leave no disconnect event, and old data is not backfilled. Inspect the session service for authoritative session state.

## Data and knowledge boundaries

- **Station identity:** the platform UUID identifies a station internally; `ocpp_identity` is the charger-supplied identity used to connect. A connector number belongs to one station.
- **Connection observation:** the gateway records `connected` or `disconnected` when it sees a socket event. At startup it changes previously connected rows to `unknown`; a crash can leave old observations until restart. Only one gateway process is supported.
- **Device report:** connector status, error code and optional device timestamp come from the charger. `received_at` is the platform receipt time. A disconnected station can retain its last status.
- **Session:** the session service records the charger-reported transaction, its tag decision, active or completed state and accepted readings. An invalid tag decision does not prove the charger stopped or that no energy flowed. The database enforces at most one active session per station and connector. Disconnecting does not complete a session.
- **Activity:** an eventually consistent history of processed events from the gateway and session service. It is not a complete audit log or automatic reconciliation mechanism.

## Failure and operation boundaries

Internal gateway-to-session mutations retry once with the same operation ID. The session service commits the operation record and response with the business change, so that internal retry can return the original response. This does not identify a charger retry after a lost OCPP response or reconnect. A committed session can remain uncertain to the charger and require manual investigation. See [session design](session-slice.md).

The outbox, projection and invalid-event quarantine retain data without automatic cleanup. A failed quarantine publication can still block later messages. There is no broker-restart or storage-loss guarantee established by the current tests. Both producers depend on their outbox write succeeding in the same transaction as the corresponding state change. See [station activity](session-activity.md).

The local Compose and Kubernetes stacks have no production authentication, transport encryption, database instance isolation or multi-replica gateway strategy. The [local Kubernetes guide](kubernetes-local.md) describes its deployment and storage limitations. Device authorization is simulated. See [station and protocol decisions](first-slice.md), [local operations](operations.md), and [migrations](migrations.md).
