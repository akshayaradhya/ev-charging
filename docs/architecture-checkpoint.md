# EV Charging Platform — Architecture Checkpoint

> **Historical planning snapshot:** This document records proposals and open questions from before implementation. It is retained for the original goals, rationale and roadmap; its implementation-status statements and decision register are not current. See [current architecture](architecture.md) and the [README](../README.md) for what exists today.

**Version:** 0.7  
**Date:** 9 December 2026  
**Status:** Working draft; product scope, workflows and domain boundaries proposed for discussion. Product, architecture and implementation plan are proposed; integrated review completed and key decisions remain open.  
**Purpose:** Record the project context, decisions, open questions and eventual implementation brief for Codex. This document evolves with the discussion; proposals are not approved decisions.

## 1. Product scope

### 1.1 Project objective — agreed

Build a functional GitHub portfolio project for a senior/staff Python backend engineer. It should demonstrate multiple Python backend services, meaningful inter-service communication (HTTP, events or both), an infrastructure and orchestration layer, and a genuine cloud element. The system should be understandable to a reviewer, support growth, and demonstrate design decisions and operational judgment.

The selected domain is an EV charging station management platform. Physical chargers can be simulated. No model or inference component is required.

### 1.2 Proposed product definition — for discussion

A charging station operator manages charging stations at one or more sites. Chargers connect to the platform, report their status and charging activity, and an operator can inspect stations and charging sessions. The project should eventually show a coherent operating system for a small fleet, rather than a collection of unrelated technical demonstrations.

Primary operator: a person or service responsible for stations and charging operations. Physical participant: a simulated charger. An operator-facing API or CLI can be the initial interface; a dedicated frontend is not required.

### 1.3 Candidate showcase capabilities — proposed, not yet committed

1. Station inventory: register and inspect stations and connectors.
2. Device connectivity: a simulated charger connects, identifies itself, and reports availability and status.
3. Charging sessions: start, report meter values, stop, calculate energy, and query session history.
4. Operations: show connection status, faults and useful session/device history; handle at least selected failure scenarios explicitly.
5. A meaningful infrastructure story: reproducible local execution, orchestration, deployment and observability; a real, verifiable cloud deployment or integration.

Possible later extensions: multiple sites, remote commands, tariffs, authorization, billing simulations, charging limits, and site-level load management. Their inclusion and ordering are not decided. The project does not require real hardware, a public frontend, real payments or model inference.

### 1.4 Candidate first vertical slice — proposed

Register a simulated charger and one connector; connect it to the platform; report availability; start a charging session; send cumulative meter readings; stop the session; query the completed session with its energy consumption. Example: 10,000 Wh to 13,500 Wh equals 3,500 Wh. The session should be persisted and retrievable after the session service restarts. Definitions of registration, authorization, identity, protocol and errors remain to be designed.

### 1.5 Open product questions

- Is the primary showcase a charging-station management backend, a charging-network operations platform or a broader energy optimization system? Proposed: charging-station management backend, expandable to network operations.
- Which product capabilities must be present in the first public portfolio release, as distinct from the first slice?
- Should remote start/stop, tariffs or site-level charging limits be part of that public release or later?
- How much operator experience is needed: API documentation and CLI, or a small UI?
- What is the acceptable time and cloud cost for development and for a reviewer to run the project?

## 2. Core workflows

**Status:** Proposed for discussion. The workflows describe product behavior, not finalized service boundaries or OCPP message sequences. Protocol-specific rules, authorization and retry semantics require separate design.

### WF-01 — Register a charging station

**Actors:** Operator, platform. **Precondition:** The operator knows the station identity and connector details.

The operator registers a station and at least one connector. The platform records their identities and makes the station available for lookup. Registration is administrative; it does not establish that a device is connected or operational.

**Expected outcome:** The station can be queried before it connects; its connection and operational status are unknown until observed. Duplicate station identity is rejected or handled according to a documented API policy (open). Authentication and enrollment are open design topics.

### WF-02 — Connect and report availability

**Actors:** Simulated charger, platform, operator. **Precondition:** Station registered under the proposed first-slice policy.

The charger connects and identifies itself. The platform processes its initial protocol exchange and records connection state. The charger reports the connector's operational status. The operator can query both connection state and latest reported connector status.

**Expected outcome:** A registered station can appear connected, and its connector can appear available, with information about when status was last observed. A transport connection, a successful protocol registration and a connector being available are distinct facts. Policy for unknown chargers and duplicate connections remains open.

### WF-03 — Start a charging session

**Actors:** Driver represented by simulator, charger, platform. **Precondition:** The station and connector are known and the connector can start a session under the chosen model.

The simulated driver initiates charging at the device. The charger submits a start request with connector, identifier, time and starting meter value as supported by the chosen protocol. The platform decides whether to accept the request and, if accepted, creates a durable session identifier and returns the required response. How driver authorization is represented in the first slice is open.

**Expected outcome:** An accepted session can be queried with its station, connector, start time and starting meter reading. A second active session on the same connector must not be created under the same station. Request identity, retry behavior and the response to failed authorization require design.

### WF-04 — Record charging progress

**Actors:** Charger, platform, operator. **Precondition:** A session exists and is active.

The charger reports cumulative energy readings associated with the connector and session, including time and units. The platform stores accepted readings and exposes the latest known progress and its observation time. Unit support and interpretation must be explicit.

**Expected outcome:** An operator can see the readings and distinguish the device's observation time from the time the platform received them when available. Duplicate, delayed, out-of-order, missing and invalid readings, plus meter resets and rollovers, require explicit rules; no behavior is presumed here.

### WF-05 — Stop and review a charging session

**Actors:** Driver represented by simulator, charger, platform, operator. **Precondition:** An accepted session exists.

The simulator initiates a stop. The charger reports a stopping meter value and time; the platform validates the request, completes the session and persists its outcome. The operator retrieves session history, including station, connector, timestamps, meter values and calculated energy.

**Expected outcome:** For a supported cumulative-energy case, 10,000 Wh to 13,500 Wh produces 3,500 Wh (3.5 kWh). A completed session and its readings remain queryable after service restart. Handling a lower stopping meter, missing stop, duplicate stop and late readings is open and must be specified; no cost calculation is required for this slice.

### WF-06 — Disconnect and reconnect

**Actors:** Charger, platform, operator. **Precondition:** An established connection, potentially with an active session.

The charger loses connectivity; the platform reflects the loss or timeout when detected while preserving previously accepted session data. On reconnect, the charger identifies itself and exchanges supported status or queued information. The platform updates what it knows and keeps unresolved session outcomes visible.

**Expected outcome:** A connection loss alone is not treated as proof that charging stopped or completed. The operator can see disconnected or stale information and an active or unresolved session as appropriate. Whether and how specific messages are queued, replayed or reconciled depends on the selected protocol and simulated-device behavior; this is not yet guaranteed.

### WF-07 — Operator review

**Actors:** Operator. **Precondition:** A station or session is registered.

The operator queries station connection and latest connector state, and retrieves active or completed sessions and meter readings. The platform returns enough identifiers and timestamps to correlate the result with operational logs.

**Expected outcome:** The operator can distinguish unavailable, unknown or stale observations from confirmed current state. Search, audit retention, permissions and a graphical interface are separate scope decisions.

### First slice and later workflows

Proposed first end-to-end slice: WF-01 through WF-05 plus the relevant query from WF-07; verify data survives a session-service restart. WF-06 is a priority follow-on whose precise recovery guarantees require design. Remote start/stop, pricing, user-facing payment and power management remain possible later workflows, not commitments.

### Workflow-level questions for architecture

1. Which state is authoritative when the transport disconnects but the physical charging outcome is unknown?
2. How is a session identified and recovered if the start response is lost? What can be deduplicated if a retried protocol message has a different identifier?
3. Which state changes must be persisted before a response is returned, and which downstream actions may occur asynchronously?
4. Which device status is reported, which is inferred, and when does it become stale?
5. Which meter values and units are supported, and how are duplicates, delays and resets handled?
6. How are unknown devices, simulated drivers and concurrent connections authorized and handled?


## 3. Domain model and service boundaries

**Status:** Proposed for discussion. These are design recommendations, not accepted decisions or implementation instructions. Protocol mapping, delivery semantics, infrastructure and phased implementation remain open.

### 3.1 Core domain concepts

| Concept | Meaning and proposed identity | Important distinction |
| --- | --- | --- |
| Site | An operator-defined location that can contain charging stations. Identified by platform site ID. | Organizational context, not a charger connection. Whether mandatory in the first slice is open. |
| Charging station | A managed charger registered with the operator. Identified by an internal station ID and a separately mapped external protocol identity. | Registration, protocol acceptance and current transport connectivity are separate facts. |
| Connector | A charging outlet belonging to a station; platform identifies it by station ID plus connector ID. | Connector number is scoped to its station. Protocol-specific station-wide status must not be mistaken for a physical connector. |
| Connection | A transport relationship between a device and gateway, with a distinct connection ID or generation and observed timestamps. | A live transport does not prove the connector is available; disconnection does not prove charging stopped. |
| Connector status observation | A device-reported status with device time if present, platform receipt time, source and freshness. | Last reported status, connection state and inferred availability should not be collapsed into one mutable field. |
| Charging session | The platform's record of a charging transaction, associated with one station and connector and a durable internal session ID. A protocol transaction ID may also be needed. | Session lifecycle is not the same as station, connection or connector status. A timeout alone is not a completed session. |
| Meter reading | An observed value linked to the station, connector and, where known, session, with quantity, unit and times. | Cumulative energy is distinct from power and interval energy; missing/late readings and resets need policy. |
| Authorization reference | A credential or identifier used to request charging, associated with a decision where supported. | A simulated identifier is not a complete user, payment or authentication system. First-slice policy is open. |
| Domain event | A versioned record of a meaningful change owned by its originating service, with a stable event ID and occurrence time. | Events represent facts; commands and external protocol messages have different purposes. Delivery guarantees remain to be designed. |

Model a station with multiple connectors, even if the first demo uses only one. A site can be optional or predefined for the first slice; don't claim multi-tenant or multi-site support until implemented. The naming is a platform abstraction, not a claim that every OCPP version has the same hierarchy.

### 3.2 Invariants and knowledge boundaries — proposed

1. An internal station ID is stable and protocol identity is mapped to it; external identity handling and uniqueness scope must be explicit.
2. For this product's first-slice policy, at most one accepted active session exists for a station/connector; enforce it at the authoritative session boundary under concurrent requests. Protocol edge cases and uncertain prior transactions need explicit treatment.
3. An accepted session has a durable internal ID and references its station and connector. Protocol transaction identity and mapping are determined by the chosen OCPP version.
4. Observation timestamps and receipt timestamps are retained where relevant. Operational status has a defined freshness policy; freshness and connection status are not interchangeable.
5. A disconnected device does not, by itself, cause a session to be marked completed. Unknown physical state can remain unresolved.
6. Compute energy for the supported cumulative-register case from compatible start/end readings, normalize units explicitly, and preserve source values. Validate negative deltas, reset, rollover and later corrections according to a documented policy rather than inventing a result.
7. A response promising a state change requires the owner to commit the decision first, subject to chosen protocol semantics; timeout after commit remains an uncertain outcome at the caller.
8. An event ID must be stable over delivery retries. Retrying an OCPP message with a different message ID cannot automatically be assumed to be the same operation; no exactly-once claim is made.

### 3.3 Proposed responsibility boundaries

| Component | Owns / responsible for | Does not own | Rationale |
| --- | --- | --- | --- |
| Charger gateway | Protocol connection lifecycle, OCPP transport and parsing, external charger identity mapping at the boundary, translating supported messages, and protocol responses based on authoritative outcomes. | Business session records or authoritative registry data. | Keeps protocol concerns separate from charging rules while retaining the synchronous path needed by some messages. |
| Station management service | Station and connector registry and configuration; canonical registration and ownership of operator-visible station/connector records. Maintains a derived last-known status view from observations, if chosen. | Live sockets; authoritative session lifecycle. | Inventory and status form an operator-facing capability distinct from protocol transport. |
| Charging session service | Session creation, session lifecycle, transaction mapping and accepted meter readings; session-specific invariants and energy calculation. | Device connections and authoritative station registry. | A single authority can enforce one-active-session policy and persist session decisions before returning required results. |
| Charger simulator | Simulated protocol behavior, connector state, charging session and meter readings, with controllable normal/failure scenarios. | Authoritative backend records. | Provides a reproducible device participant; simulator behavior must not be treated as proof about every real charger. |

Each authoritative service should control writes to its own data. Separate logical ownership does not require separate database servers, nor does it justify an independently deployed service in every case. The initial recommended decomposition is gateway plus **two business services** to satisfy the portfolio objective with meaningful capabilities; if onboarding and session rules remain too tightly coupled in the first slice, combine station management and sessions behind one business service and record the reason rather than force a boundary.

### 3.4 Connection and status ownership — proposed

The gateway knows live connection state locally. The station management service may maintain a timestamped operational projection for operator queries. The projection is a last-known observation, not proof of current socket state; a gateway crash, lost event or restart can make it stale. Define status freshness, gateway instance identity, reconciliation and a strategy for duplicate or superseded connections before promising accuracy across replicas. A late disconnect from an old connection must not automatically invalidate a newer connection; connection generation/fencing is a candidate, not yet specified.

### 3.5 Cross-boundary start example — illustrative

1. Charger sends a start request to the gateway.
2. Gateway validates and translates supported protocol details, including external charger identity.
3. The platform resolves the station and connector and checks authorization/eligibility according to the selected design; whether validation is synchronous, cached or locally available is open.
4. The session owner atomically checks its invariant and persists the accepted session and protocol mapping.
5. Gateway returns the protocol-required response using that decision; if the response is lost after commit, the outcome is uncertain to the charger.
6. Other operator views can update asynchronously if their temporary staleness is acceptable. Persisting/publishing an event and handling retries safely require a later design.

There is a real trade-off: a synchronous gateway-to-session call makes authorization and transaction ID assignment explicit but introduces runtime dependency and timeouts. Asynchronous messaging is appropriate for other updates only where its consistency and recovery semantics meet the workflow. Transport and timeout policies remain open.

### 3.6 Why not more services yet?

Dedicated tariff, payment, notification, analytics or user-management services lack an agreed first-slice business responsibility. Add such boundaries when a concrete workflow warrants them; do not create them simply to increase the service count. Conversely, a single deployable would simplify development but would not by itself satisfy the user's stated multi-service showcase goal.

### 3.7 Open architectural questions

- How are station and connector existence checked without unsafe cross-service consistency gaps or synchronous dependencies everywhere?
- How are OCPP identities scoped, authorized and mapped to station IDs? Is unknown-device onboarding allowed?
- Which data about connection attempts and raw protocol messages is retained, for how long, and with what privacy controls?
- What is the source of truth for a connector's last reported state and how is staleness represented after gateway failure?
- How are multiple simultaneous connections, session-start retries, uncertain outcomes, and recovery handled by the selected OCPP version?
- Which readings require durable session association and how are meter resets, rollover, units and corrections treated?
- What mechanism and data model guarantee uniqueness and concurrency control for a connector across replicas?
- Should station management be a separate deployable for the first release, or a module in the charging service initially?


## 4. Communication and state

**Status:** Proposed architecture, not an approved final design or implementation instruction. Protocol version, broker, data stores, timeout values and first-release guarantees remain open.

### 4.1 Communication principles

1. A device-facing request receives the response required by the chosen OCPP version. Whether a protocol response means acceptance, successful persistence or something else is defined per message; transport success is not proof that a physical action completed.
2. A synchronous path is a candidate where the gateway needs a session-owner decision and identifier before returning a response. Side effects whose consistency permits delay can consume events asynchronously.
3. Each service owns its authoritative state. A projection or cache is explicitly identified as potentially stale, with a means to observe freshness and recover.
4. An accepted state transition must not be reported as durable unless committed by its owner. A timeout after a commit can still leave the caller uncertain.
5. Internal events describe completed facts; commands request actions; protocol messages are translated at the gateway. Event publication and consumer delivery are different steps.

### 4.2 Proposed communication paths

| Interaction | Candidate mechanism | Required result / consistency | Open considerations |
| --- | --- | --- | --- |
| Charger ↔ gateway | OCPP over WebSocket | Protocol-appropriate response; connection is maintained by one gateway instance. | Version and subset, authentication, reconnect and simultaneous connection handling. |
| Operator → station management | HTTP API | Registration response should reflect durable registry commit. | Idempotency, authorization and station/connector provisioning policy. |
| Gateway → station management | Synchronous lookup or versioned local projection; choose based on correctness needs. | Resolve external identity and eligibility without accepting an unknown or disabled station contrary to policy. | Registry changes, stale cache, availability and race between lookup and station disablement. |
| Gateway → session owner | HTTP request/response is the leading proposal for session start and other operations needing an authoritative result. | Session service checks invariants and commits a decision and mapping before returning success. | Timeouts, retries, partial failures, error mapping and authorization. |
| Session owner → downstream services | Brokered domain events, using a durable handoff such as a transactional outbox if adopted. | Event is written atomically with the committed business change; downstream processing is asynchronous. | Broker choice, durability, retry, duplicate handling, ordering and retention. |
| Gateway → station status view | Asynchronous observations are a candidate. | Operator sees a timestamped last-known view; it may lag actual device state. | Transport of observations, lost disconnect events, stale state and reconciliation. |
| Operator → session owner | HTTP query | Reads authoritative session and accepted readings. | Pagination, correction history and API stability. |

### 4.3 Start request, commit and uncertain response

1. Gateway receives a start message and resolves the station, connector and request context.
2. Gateway requests an authoritative start decision from the session owner within a bounded timeout. Registry and authorization interactions are still to be specified.
3. The session owner validates the request and atomically enforces the active-session invariant, persists its result and any required protocol transaction mapping. If an outbox is adopted, event intent is persisted in that same transaction.
4. The gateway maps the service result to the response required by the selected protocol. Do not claim protocol conformance until message-specific behavior is verified.
5. If the request times out, the gateway must not assume either commit or rollback. Preserve or surface an uncertain result according to a designed reconciliation policy; exact external protocol response and timing are open.

**Idempotency proposal:** persist a scoped operation key and result with the state transition, reject reuse with a conflicting payload, and return the recorded result for the same operation when safe. The scope, retention and semantic fingerprint need design. A protocol message ID is useful for an identical replay but is not proof that a new ID denotes a new physical charging transaction or that all chargers reuse IDs. Never silently merge or create based only on an unvalidated heuristic. If the operation cannot be confidently matched after a lost response, flag for reconciliation and prevent unsafe duplicates as specified by the chosen policy.

### 4.4 Events and recovery — proposed design target

Candidate events: `session.started` and `session.completed` emitted by the session owner; station connection/status observations emitted by their actual source, subject to a separate design. Minimum event envelope: globally unique stable event ID, event type and schema version, owning source, aggregate ID, occurrence timestamp, correlation/causation information where available, and payload. Versioning, units, sensitive-data minimization and retention must be explicit.

- Atomically persist domain state and the corresponding outbox record where a database transaction supports both.
- A publisher retries pending rows and uses the same event ID on retries. Broker acceptance/acknowledgement is not evidence that a consumer processed the event.
- The proposed target for eligible event paths is at-least-once delivery **only when the selected broker, configuration, retention and recovery process support and verify it**. Otherwise document the actual guarantee. Do not claim exactly-once delivery.
- A consumer atomically records its processed-event ID and applies its own business effect in the same local transaction where feasible, then acknowledges. Duplicate deliveries must not repeat that local effect. External side effects need their own idempotency or reconciliation.
- Ordering across messages or partitions is not assumed. Define per-aggregate sequencing or stale-update handling if the product relies on ordering.
- Multiple outbox publishers need a safe claiming/lease approach; dead publisher recovery, backoff, poison messages, alerting and replay are open. An outbox alone cannot recover an event lost by a broker after the publisher marks it sent.

The aMQTT spike's unobserved post-commit/pre-ack redelivery is an unresolved test result, not a universal broker property. Mosquitto and its persistence behavior were not verified. Do not adopt the spike broker solely because it was used in an experiment.

### 4.5 State and freshness

The authoritative station/connector registry is owned by station management; session state and accepted readings are owned by the session service; live connection state is observed by the gateway. A station status API may expose a last-known projection derived from gateway observations. It should include observation/receipt time, source and a freshness indicator or a clear unknown state. A gateway crash can leave a previous 'connected' observation stale; no operator-facing endpoint may silently equate an old projection with a current live socket.

For a connector, distinguish at least: registered configuration, connection observation, last device-reported status, status freshness and session lifecycle. On disconnect, retain the last report and show it as potentially stale; don't infer an ended session. Define heartbeat/timeouts and their semantics later. For simultaneous or replaced connections, a scoped connection generation/fencing approach is a candidate; a late disconnect from the old generation must not override the newer active one. Its authority and durable recovery are open.

### 4.6 Meter readings and session completion

Represent measurement quantity, unit, raw value, device-observed time when available, receipt time, source station/connector and associated transaction where known. In the initial supported case, energy is calculated from compatible cumulative import-energy start and end readings after explicit normalization; Wh is the candidate canonical unit. Preserve raw values, don't substitute power for energy, and don't silently calculate a negative result. Cases involving meter reset, rollover, missing or late readings and corrections remain open pending product policy. Deduplication must be based on a defensible source identity; equal values or timestamps alone are not proof of duplication.

### 4.7 Failure cases to specify and later test

| Failure | Proposed treatment / unresolved decision |
| --- | --- |
| Session service unavailable before a start decision | Do not claim an accepted durable session; map failure to a protocol-compliant response or timeout as designed. |
| Service commits but gateway loses response | Record uncertain outcome and reconcile; only replay using a reliable operation identity. |
| Charger disconnects mid-session | Keep session open/unresolved as defined; connection loss is not a stop event. |
| Status projection lags or gateway dies | Expose stale/unknown information; reconciliation and expiry strategy open. |
| State committed but broker unavailable | Persist event intent; retry publication under a defined policy; monitor backlog. |
| Broker accepts then publisher crashes | Duplicate publication can occur; test idempotent consumer effects. |
| Consumer commits then crashes before acknowledgement | Expect redelivery only if broker/session/ack configuration guarantees it; test selected broker and verify. |
| Old connection sends a late disconnect | A newer connection should not be marked offline solely by an old event; define and test generation logic. |
| Meter data is duplicate, delayed, out of order or inconsistent | Preserve source context and apply documented policy; no automatic correctness claim. |

### 4.8 Open decisions

- OCPP version, supported messages and exact message-level acknowledgements; gateway ↔ service timeout budgets and error mapping.
- Authority and lifecycle for external charger identity, authorization, registry changes and connection generations.
- Broker technology and durable configuration, actual recovery semantics, ordering, retries, poison messages and dead-letter/replay policy.
- Operation key scope/retention and reconciliation process when a new protocol message ID is used.
- Status freshness thresholds and reconciliation after gateway, broker or projection restart.
- Persistence technology, migrations, outbox claiming and event envelope/schema compatibility.
- First-slice accepted meter unit/quantity and handling of invalid, delayed or corrected readings.


## 5. Infrastructure and operation

**Status:** Proposed reference design, subject to discussion and practical verification. Nothing in this section claims that the platform, container configuration, Kubernetes deployment, cloud resources or CI have been implemented or validated. Earlier spike artifacts are evidence only (§7).

### 5.1 Goals and constraints

1. A reviewer can run a complete simulator-to-session workflow locally without a cloud account, real charger or paid service.
2. The platform demonstrates service packaging, orchestration and operational visibility in a form a reviewer can inspect.
3. A real cloud integration should serve a product capability and be verifiable; generated infrastructure alone is not evidence of deployment.
4. Developer setup and ongoing cloud costs must be understandable and controlled; exact budget, provider and deployment duration remain open.
5. Keep local demo credentials and network exposure separate from a cloud environment. Do not represent a simulation as a production charging system or claim OCPP certification.

### 5.2 Local development environment — proposed

Use container images and Docker Compose for the gateway, station and session services (subject to §3 boundary decision), broker, persistence and simulator. Each service can also have a documented direct development mode where useful. The local workflow should provide repeatable seed station data, an operator API, a simulated charger, and a command/script to complete a session and retrieve it. Readiness checks should reflect actual dependencies, not simply process startup.

The simulator should be an explicitly launched demo client rather than an uncontrolled loop that creates duplicate sessions at every startup. Local state survives ordinary process restarts; an explicit cleanup command describes which named volumes it deletes. A fresh reviewer should not need real device credentials, secrets or cloud access. Provide logs and diagnostics and document supported operating system and prerequisites once tested.

Local storage/broker technology remains open. PostgreSQL is a candidate for business data, and a broker with documented persistence and consumer recovery is a candidate for internal events. Compare options in §4 before selecting; MQTT was used in a spike, not approved as the internal event broker. Each service owns its data; initial separate schemas or databases on one local server may be reasonable, provided cross-service direct writes are prohibited and transaction boundaries are explicit.

### 5.3 Kubernetes orchestration — proposed

Provide a local Kubernetes path, such as a local development cluster, after the Compose scenario works. Define deployments, services and configuration for application components; choose manifests, Kustomize or Helm based on actual requirements. State and broker deployment in local Kubernetes must be clearly designated demo versus durable; avoiding unsupported claims about recovery or replication.

Gateway replicas introduce a specific concern: each WebSocket is attached to a particular gateway instance. Reconnection, routing, duplicate station connections and stale status projections need an explicit design (§3–4), not just more replicas. Separate readiness and liveness policies, request/resource bounds, graceful shutdown and disruption behavior should reflect actual component behavior. Demonstrate a restart or replacement with measurable results before claiming recovery or scaling.

### 5.4 Cloud — proposed option and acceptance

Candidate provider: AWS, subject to confirmation and access. A possible first cloud capability is a **session history export** stored in a private object-storage bucket: an operator requests an export for a time range; the platform creates the artifact, stores it through an adapter, and returns its metadata. The same feature should work with a local storage adapter for reviewers without cloud credentials. This is a candidate product feature, not yet a committed first-slice requirement; if we do not include exports, choose another genuine integration with comparable value.

Use Terraform where it helps reproduce the chosen cloud resources and document initialization, state handling, outputs and teardown. The real-cloud acceptance test must verify the actual selected behavior end to end, record what was created, and clean it up. Do not commit secrets or state files containing sensitive data. Estimate expected costs and secure a spending limit or use a user-supplied budget before creating billable resources. Keep infrastructure plans reviewable and destroy only resources created for this project when appropriate.

A cloud-hosted control plane and remote simulator would offer a stronger end-to-end deployment story than a storage integration alone, and remains a later option. Managed Kubernetes, managed databases and public ingress may incur costs and operational complexity; they are not required for the first release and no choice between them has been made. Local Kubernetes plus a real cloud storage integration does not equal a cloud-hosted Kubernetes deployment; describe each claim precisely.

### 5.5 Build, testing and CI — proposed

- Check formatting, lint and typing to the extent adopted by the team; test behavior rather than mirroring implementation.
- Unit-test deterministic business rules such as session energy calculations and service invariants.
- Use integration tests for service/database boundaries, gateway protocol exchanges and event handling with actual chosen dependencies.
- Provide an end-to-end test: registered station → simulator connection → charging session → meter updates → completion → operator query; include service restart verification when persistence is available.
- Add selected failure tests: duplicate request with explicitly defined identity, response lost after commit, publisher crash, consumer recovery and stale connection status. Distinguish simulated faults, real broker tests, independent charger interoperability and protocol compliance testing.
- CI should start its declared dependencies, run the relevant checks and report failures. Container image building and Kubernetes validation are candidates; actual cloud deployment in CI is optional, requires a configured account and must not be claimed unless run.

### 5.6 Observability and operator experience — proposed

Structured logs should carry station/connector/session identifiers and correlation/causation IDs where available, with device secrets and sensitive identifiers excluded or appropriately redacted. Timestamps should be UTC and distinguish observed versus received where relevant. Make protocol failures and unknown outcomes diagnosable without recording unnecessary raw payloads.

Candidate metrics: connected or stale stations, session starts/completions/errors, gateway response latency, event publication/consumer lag and oldest pending outbox item. Candidate tracing: a session start across gateway and session owner, then through event publication and consumption; asynchronous propagation must preserve relevant correlation context. Select a small set first, verify what is actually instrumented, and provide a short demo/runbook showing how to investigate a failed session. Health/readiness endpoints must not claim a device is healthy based only on an old observation.

### 5.7 Security baseline — proposed, scoped

Separate local-only assumptions from externally reachable deployments. Define operator authentication/authorization, charger identity and enrollment, encrypted transport, service identity/authorization, secrets handling and least-privilege cloud permissions before exposing endpoints externally. Local anonymous brokers and mock authorization from spikes are not production designs. Scope any implementation to the demo and document unimplemented controls; do not add real payments or use real personal or customer data.

### 5.8 Release and verification evidence

README should distinguish: what is implemented, how to run it, which workflow is demonstrated, architecture and service responsibilities, test commands, observed failure behavior, cloud components actually verified, cost and cleanup, and known limitations. Include concise architecture decision records and a demo script. Public-repository publication and connecting/deploying to an external account are later steps; this checkpoint does not assert they occurred.

### 5.9 Open decisions

- Local operating system, CPU/RAM availability, Docker availability and reviewer startup target.
- Kubernetes mechanism, operational scope and which stateful dependencies run in the cluster.
- Cloud provider/account, budget, deployment duration and whether exports are an appropriate product feature.
- PostgreSQL versus alternatives, broker technology and demonstrable durability/recovery guarantees.
- CI provider and which container, integration and Kubernetes checks are actually available.
- Authentication and enrollment scope for local, cloud and simulated devices.
- Telemetry, dashboard, trace tooling, retention and concrete operational targets.


## 6. Implementation plan and Codex handoff

**Status:** Proposed plan for discussion. Product scope, workflows, boundaries, communication and infrastructure in §§1–5 remain proposals unless specifically identified as agreed. This section is not an authorization to assume open decisions are settled. No new implementation is made by creating this checkpoint.

### 6.1 Target and increment boundaries

Target: a public, runnable, backend-focused portfolio project demonstrating more than one Python service, simulated chargers using a defined OCPP subset, a coherent charging-session workflow, meaningful service communication, infrastructure/orchestration, and a verified cloud integration or deployment. Exact public-release scope remains to be agreed.

Use small, reviewable vertical increments. At each increment: record the objective, chosen assumptions, files changed, how to run it, behavior-based tests and results, limitations, and design decisions needing user review. Keep an executable baseline between increments. Do not add services, brokers, frameworks or cloud infrastructure solely to increase the count of technologies.

### 6.2 Pre-implementation alignment — gate G0

Before treating this document as an implementation specification, agree or explicitly defer with a safe local assumption:

1. Product boundaries and first public-release capabilities (§1), including whether multiple sites, remote commands and tariffs are required.
2. OCPP version and minimum supported messages; independently verify selected version behavior and dependency compatibility; state conformance limits.
3. Initial component boundaries and data ownership: recommended gateway, station management and charging session capabilities (§3), with a reasoned first-slice deployment split.
4. Registration/identity and simulated authorization policy; behavior for unknown chargers; session-start response and timeout semantics.
5. Database, broker and event/retry approach, including what local guarantees are realistically testable. Resolve registry/session validation and concurrent writes.
6. Local runtime prerequisites and cloud provider/budget. If no cloud account is available, proceed locally and explicitly keep cloud verification open; do not claim cloud acceptance.
7. Decide whether to reuse, refactor or discard the exploratory spikes after an independent review. A previously generated spike is not a mandated baseline.

Record decisions and reasons in §8 and keep unresolved items open. The user can choose to authorize a bounded local implementation while other nonblocking items remain deferred; cloud actions requiring credentials or incurring cost require appropriate access and an agreed budget.

### 6.3 Proposed milestones

#### M0 — Repository and design baseline

**Objective:** Establish a maintainable project foundation and an explicit implementation contract.

**Work:** Create or connect the chosen repository location; record architecture decisions, system boundaries, development prerequisites and first-slice acceptance criteria. Review spike code and the failed broker recovery probe; identify reuse candidates and risks. Add a minimal automated check appropriate to the initial structure. Do not copy code blindly or claim a tested deployment.

**Acceptance:** A reviewer can identify the problem, intended workflow, service responsibilities, what is and is not implemented, and how to run the checks. The first implementation work item and assumptions are recorded. No GitHub repository, branch or public publication is implied until actually created.

#### M1 — Station inventory and simulated charger connectivity

**Objective:** An operator can register a station and connector, and a simulated device can connect and report status.

**Work:** Implement the agreed registry API and gateway/device exchange for a documented OCPP subset. Establish internal station/connector identity, distinguish administrative registration, protocol acceptance, connection and reported status. Persist registration and make last-known state queryable. Define a local policy for simulated credentials.

**Acceptance:** In a repeatable local scenario, register a station, connect its simulator, observe reported status and query it through the operator API. Demonstrate the selected policy for unknown identity and verify registration survives an owning-service restart. Test actual supported messages and error paths. A connection or status observation is not represented as continuously current without a freshness policy.

#### M2 — Persisted charging session

**Objective:** Complete a charging session and make its result available through an API.

**Work:** Start a session via the simulator, persist its identity and supported protocol mapping before responding as appropriate, receive cumulative import-energy readings, stop it and calculate consumption. Enforce the agreed concurrency invariant. Provide the documented synchronous service path where an authoritative decision is needed.

**Acceptance:** From 10,000 Wh start to 13,500 Wh end, a query returns a completed session with 3,500 Wh consumed and recorded readings. Data remains available after an owning-service restart. A concurrent or conflicting second start follows the documented policy. A meaningful end-to-end test runs over actual gateway and service boundaries. Unsupported meter cases are explicit.

#### M3 — Events and an operator-facing derived view

**Objective:** Demonstrate useful asynchronous communication across service-owned data.

**Work:** Publish selected committed domain events using the agreed durable-handoff design. Implement a distinct consumer with a product purpose, e.g. station/session activity history or operational status view, not merely a counter unless that is a deliberate first test. Preserve stable event IDs, versioning, ownership and correlation.

**Acceptance:** Session start and completion appear in the downstream view after a documented convergence period/condition. Tests cover publisher crash after broker acceptance and before marking sent, duplicate event processing, and consumer restart. Exact broker configuration and any at-least-once claim must be verified; broker acknowledgement alone is not consumer processing. Clearly state event ordering and broker-restart limitations.

#### M4 — Device interruption and reconciliation

**Objective:** Make uncertain and stale state visible and handle a selected supported recovery scenario.

**Work:** Define and implement disconnection during an active session, status freshness and reconnection. Address response lost after session commit using a defensible operation identity; document behavior when message ID changes and cases requiring manual reconciliation. Avoid silently creating two active sessions or inventing completed physical outcomes.

**Acceptance:** A test disconnects the simulated charger mid-session and shows that the system does not falsely complete the session. It reconnects under the specified simulator/protocol behavior and verifies the resulting state. Another test covers the selected lost-response retry boundary. Document what is not supported and test duplicate connection/late disconnect behavior if included.

#### M5 — Reproducible local operations

**Objective:** A reviewer can run the complete project and diagnose a deliberate failure.

**Work:** Containerize components and create a Compose setup with appropriate persistent volumes, local credentials, readiness checks, seed/demo controls and cleanup. Add CI checks, structured logs, session correlation, and a small set of useful metrics; provide trace instrumentation where adopted. Document and execute representative scenarios.

**Acceptance:** On a Docker-capable environment, a fresh checkout starts the stack using documented commands, completes a session and retrieves both authoritative and derived results. Restart at least the owning service and check persistence. Run the documented failure demonstration. CI and container claims must be backed by successful execution; YAML parsing is not a Compose run.

#### M6 — Kubernetes orchestration

**Objective:** Run the platform on a local Kubernetes cluster and verify a realistic service restart.

**Work:** Provide manifests/Kustomize/Helm as selected, configuration and secrets approach appropriate to local use, health/readiness, resource requests/limits and graceful shutdown as applicable. Define how stateful dependencies are operated; clearly scope durability. Document gateway connection behavior and replica limitations.

**Acceptance:** On an available local Kubernetes environment, deploy from documented commands, complete a simulator session, replace or restart a selected component and verify the documented recovery behavior. Record commands and outcomes. If the environment is unavailable, prepare files only and label the milestone unverified.

#### M7 — Real cloud capability

**Objective:** Verify a useful cloud integration or deployment while keeping local operation viable.

**Work:** Choose a cloud capability based on product value and account/budget constraints. Candidate: session-history export to private cloud object storage with a local adapter. Use Terraform for selected resources where appropriate; document configuration, state management, cost, credential handling and teardown. Cloud-hosted application or Kubernetes deployment is a distinct optional objective, not implied by object storage.

**Acceptance:** Execute and verify one real cloud workflow and show its output; record provider, resources, verification evidence and cleanup. No live account, deployment or cost claim without actual verification. If no cloud access or budget is available, maintain a runnable local alternative and mark cloud work blocked or unverified.

#### M8 — Portfolio review and publication readiness

**Objective:** Make implemented work easy for an unfamiliar reviewer to assess.

**Work:** Review architecture, actual implementation and user experience against the target jobs. Write a concise README with setup, architecture, API examples, demo, failure behavior, tests and measured limitations. Provide decision records for significant trade-offs and a repeatable demo. Review licensing and independently developed code, dependencies and examples.

**Acceptance:** A reviewer can run the documented local workflow, locate the key code and tests, understand what was actually built and which claims are not supported. Verify any deployment and status badges rather than invent them. GitHub publication occurs only when an authorized repository/destination and relevant access exist; do not claim it has occurred.

### 6.4 Initial work-item proposal for Codex — after G0

**Task:** Review the agreed checkpoint and existing exploratory artifacts. Create a concise repository plan and implement only the first approved vertical increment (M0/M1 or a narrower agreed slice).

**Inputs:** This checkpoint and explicitly selected spike artifacts; repository access or a designated local project directory. Treat spikes as optional evidence. Confirm current repository contents and applicable instructions before making changes.

**Required output:** A brief implementation approach and deviations; files changed; runnable instructions; checks run with results; limitations; decisions or blockers requiring the user's attention. Do not add unapproved product scope, imply protocol compliance, copy confidential prior-employer material, provision billable resources or publish externally without the relevant authorization.

**Review:** User inspects design choices and code, runs or reviews the behavior, corrects assumptions and agrees on the next increment. Small routine decisions within the agreed scope do not require repeated confirmation.

### 6.5 Open handoff decisions

Repository location and account; existing spike reuse; minimum public-release scope; protocol/library; broker and persistence; event consumer's real product purpose; deployment platform; cloud provider and budget; local tools; and review cadence. These choices should be resolved progressively rather than treated as already decided.


## 7. Evidence from exploratory spikes — not architecture decisions

The following experiments were created before the architecture discussion. They can inform future work, but no code or technology choice is automatically adopted.

- `ocpp_connection_spike.zip`: a Python OCPP 1.6 charger and gateway exchanged boot and available-status messages locally using the same library on both ends; this did not establish independent interoperability or full conformance.
- `ev_session_architecture_spike.zip`: a simulated charger, gateway and session service completed a local session over OCPP and HTTP; SQLite state survived a service restart. No broker in this experiment.
- `ev_session_reliability_spike.zip`: local service-boundary replay using the same charger/message ID returned the original transaction ID; an outbox row was recorded with state changes. This did not establish how real chargers retry with new IDs.
- `ev_charging_messaging_spike.zip`: with a local MQTT broker, publisher crash after broker acknowledgement and before outbox marking produced two deliveries with one consumer record. This did not prove durable delivery across broker restart.
- `ev_charging_local_stack.zip`: a full OCPP-to-consumer process test passed. Docker Compose was prepared but not run in the available environment; Mosquitto persistence was not verified.
- `ev_charging_recovery_probe.zip`: using local aMQTT with a named test client, offline delivery after reconnection was observed while the broker stayed running. An event committed before consumer crash and before acknowledgement was not observed to redeliver within five seconds; the test remains failing and its cause is unresolved. This is not evidence of Mosquitto behavior. Test username mode is not real authentication.

OCPP 1.6 and the Mobility House Python library were used in spikes. OCPP version, protocol compatibility and library selection remain open. The OCPP 1.6 StartTransaction response includes a transaction ID and authorization status; the ownership and synchronous response path must be designed.

## 8. Decision register

| ID | Status | Decision or question |
| --- | --- | --- |
| D-01 | Agreed | EV charging station management is the selected project domain. |
| D-02 | Agreed | Build a functional, backend-focused Python portfolio project with multiple services, infrastructure and a cloud element. |
| D-03 | Agreed | Simulated physical chargers are acceptable; model/inference idea is dropped for now. |
| D-04 | Open | Product scope and public-release capabilities. |
| D-05 | Open | Protocol version, supported subset and library. |
| D-06 | Open | Service boundaries, data ownership and event contracts. |
| D-07 | Open | Broker, databases, local stack and deployment environment. |
| D-08 | Open | Reliability guarantees, reconciliation and failure handling. |

## 9. Version history

| Version | Date | Change |
| --- | --- | --- |
| 0.1 | 2026-12-09 | Establish checkpoint, record agreed goals and proposed product scope, preserve spike evidence, and mark remaining design sections open. |
| 0.2 | 2026-12-09 | Add proposed core workflows, expected outcomes and workflow-level architecture questions. |
| 0.3 | 2026-12-09 | Add proposed domain concepts, invariants, service ownership and boundary trade-offs. |
| 0.4 | 2026-12-09 | Add proposed communication paths, state boundaries, event recovery and unresolved failure semantics. |
| 0.5 | 2026-12-09 | Add proposed local, Kubernetes, cloud, CI, observability and operational design. |
| 0.6 | 2026-12-09 | Add proposed phased implementation plan, acceptance criteria, prerequisites and Codex handoff. |
| 0.7 | 2026-12-09 | Add integrated architecture review, recommended defaults, risks and first Codex work item. |

## 10. Architecture review — first implementation readiness

**Review status:** First integrated design review; recommendations are proposed defaults, not user-approved decisions. This is not an implementation authorization and no earlier 'proposed' language is upgraded to 'agreed' by this review. Review date: 9 December 2026.

### 10.1 Overall assessment

The architecture is coherent as a direction, but v0.6 is not yet a precise implementation contract: several choices that affect identity, concurrency and protocol responses are open, and the current milestone list can lead to infrastructure work before the business behavior is defined. The earlier exploratory code proved limited communication paths only, and includes an unresolved broker recovery test. It is not a release baseline or evidence of production readiness.

Recommended target for the first portfolio release: station registration, one or more simulated chargers and connectors, a complete session with meter readings, an operator query, a meaningful asynchronous session activity view, a repeatable local environment, at least one controlled recovery scenario, and an infrastructure story that distinguishes implemented local/Kubernetes/cloud work from plans. Do not require billing, optimization, full remote control, live devices or a frontend unless later selected. This target is proposed; distinguish it from the smaller first increment.

### 10.2 Recommended initial decisions — proposed, not approved

| ID | Proposal | Rationale | Cost / alternative |
| --- | --- | --- | --- |
| AR-01 | OCPP 1.6 JSON over WebSocket for a documented subset, using a maintained Python OCPP package, subject to validating exact version and message behavior. | Existing spike exchanged boot/status/start/readings/stop and the library supplies message handling. | 2.0.1 has a different transaction model; 1.6 subset is not complete interoperability or certification. Confirm library version/licence and security for implementation. |
| AR-02 | Three backend components: OCPP gateway, station registry, session service; separate simulator. | Two business capabilities plus a protocol boundary demonstrate multiple Python services. | More independent processes and inter-service dependencies for a small first slice. A gateway plus one business service is a valid simplification if station/session split creates unjustified complexity. |
| AR-03 | Synchronous gateway-to-session request for protocol messages requiring an authoritative decision; commit session state before successful response. | Makes decision and transaction identity ownership explicit. | Service outage or timeout affects a device-facing exchange. A timeout after commit is uncertain; exact error response must follow verified protocol behavior. |
| AR-04 | PostgreSQL locally, with service-owned tables/schemas or separate databases on one server, and enforced write ownership. | Supports transactions, migrations and database-enforced concurrency while remaining runnable locally. | More operational setup than SQLite; schemas alone do not enforce access restrictions. Define isolation and credentials. |
| AR-05 | Evaluate RabbitMQ with a durable queue, persistent messages, publisher confirms and manual consumer acknowledgements for internal domain events; test its actual configuration. | Suits a work-queue/event-consumer example and has explicit confirmation mechanisms. | Additional dependency; setup does not automatically guarantee end-to-end at-least-once delivery. MQTT remains an alternative; aMQTT test failure is not evidence that MQTT is inherently unsuitable. |
| AR-06 | Transactional outbox in the session service and consumer-side deduplication in the consumer's own transaction. | Candidate for atomically coupling authoritative state and event intent while tolerating duplicate publication. | Broker loss after publisher confirmation and marking sent, bad routing, retention and external side effects still require specific guarantees and tests. |
| AR-07 | Docker Compose for initial local operation; local Kubernetes after working local flow; real cloud component later. | Directly supports reviewability and original infrastructure objective. | Docker/Kubernetes available to user and CI has not been verified. Running local Kubernetes is not cloud Kubernetes. |

These are proposed engineering defaults. They may be changed without rewriting product workflows, but choices must be explicitly recorded in §8 when accepted. RabbitMQ documentation separates publisher confirms from consumer acknowledgements; PostgreSQL supports partial unique indexes, a candidate for enforcing an active-session constraint (sources below). Neither feature alone establishes application correctness.

### 10.3 Integrated request and data flow

1. Operator registers a station and connector with station registry. Their IDs and external OCPP identity mapping are distinct. For first slice, use a fixed pre-registered demonstration credential; production-grade enrollment and authorization are out of scope but not misrepresented.
2. Simulator connects over OCPP; gateway verifies identity and processes supported messages. Unknown device policy remains to be selected. Gateway publishes or records connection/status observations according to the chosen durability and freshness policy.
3. A station status view reflects last-known connection and device-reported connector state with freshness and source metadata; it may lag. It cannot assert a live connection based only on an old event.
4. On a session start message, the gateway synchronously calls the session authority. How it obtains a current, valid station/connector association and authorization must be specified. The session owner persists accepted decision and protocol transaction mapping transactionally and returns the result.
5. The gateway sends the appropriate protocol response. A response loss after commit remains uncertain to the charger; do not silently invent a safe deduplication key across protocol message IDs.
6. Meter readings and stop messages are validated and persisted according to accepted protocol and data policies. Session owns its accepted readings, timestamps and energy calculation.
7. A persisted domain event is delivered to an independent operator-facing activity view (proposed), where it is deduplicated and made queryable. This is a genuine consumer capability, but does not supersede authoritative session state.

### 10.4 Key design risks and resolutions to specify

**Identity / registry consistency.** A cached station lookup could be stale between device enrollment and a session start. First release should define a concrete policy: e.g. reject unknown devices, use a synchronous registry read for start, and avoid destructive deletion of stations with session references. A read alone does not eliminate the race with a concurrent disable operation. Until that race is designed (version/lease/reservation or co-located authority, for example), restrict concurrent disablement or explicitly document the limitation; do not claim it solved.

**Session uniqueness.** Application-side check-then-insert is insufficient under concurrent requests. Proposed database-enforced uniqueness over the exact states which block a new session; define how 'uncertain' sessions affect that set. Verify with simultaneous start tests against the chosen database. A database constraint is part of a complete solution, not the whole protocol policy.

**Authorization and protocol meaning.** A simulated credential policy is sufficient for a local demo if explicit, but a charging-start message is not necessarily a prior physical permission gate. Verify the chosen OCPP message semantics before mapping a policy decision to response; handle device actions and protocol error cases honestly.

**Lost response / duplicate.** Persist correlation keys and original responses when a request identity is demonstrably stable, with payload-conflict detection. When a charger retries with a different ID, the mapping may be ambiguous: maintain an unresolved case and prevent unsafe duplication under a documented policy. Do not assert all chargers reuse OCPP message IDs across retries.

**Connection lifecycle.** A gateway's socket is local to an instance. A timestamped station projection can be stale; use defined timeout and reconcile on startup. Guard against an old connection's disconnect event overriding a newer connection with an authoritative epoch/fencing scheme, if implemented; for the first demo a single gateway and explicitly documented limitation is acceptable.

**Event correctness.** Outbox state, broker acknowledgement, consumer acknowledgement and consumer effect are distinct. Use durable topology and publication settings appropriate to chosen broker, handle unroutable messages, test retention/restart/offline consumer behavior, and scope at-least-once guarantees to verified conditions. External side effects need separate idempotency. The volatile aMQTT spike is neither proof nor disproof of RabbitMQ behavior.

**Scope and portfolio maturity.** M0–M2 make a useful vertical slice but do not fulfill all original showcase goals. M3 onward must produce an actual second service communication path, orchestration and verified cloud component; do not present an early slice as the completed portfolio. Conversely, scale and fault tolerance must be measured/tested, not inferred from Kubernetes manifests.

### 10.5 Suggested first work item for Codex

After the necessary project setup choices are made, ask Codex to inspect the available source and this checkpoint, then implement **station registration plus charger boot/status** with a repeatable local run and one end-to-end test. It should propose the protocol/library versions and explain the service boundary before editing; record assumptions and divergences in the repository. Session charging, broker and cloud infrastructure can be addressed in the next approved increments, unless a specific initial decision is required to avoid rework.

Minimum acceptance: register station and connector; simulator connects under the supported subset; operator queries last-known status and observation time; unknown device follows the documented policy; registry survives service restart. An independently implemented charger interoperability test is desirable later, not implied by using the same Python library for both ends.

### 10.6 Reviewable decisions still needed

- Confirm or adjust the proposed first-public-release scope and AR-01 through AR-07. These are recommendations, not an agreed record.
- Choose repository location / account and how to bring the checkpoint to Codex; no GitHub repository or publication exists by implication.
- Confirm whether local Docker/Kubernetes environments are available; choose cloud account, budget and intended deployment when cloud work begins.
- Define station registration and simulated authorization, exact protocol-subset semantics, OCPP retry identity, uncertain state and station disable/start races.
- Decide the genuine downstream event consumer, retention and broker durability configuration, with failure-injection tests.
- Review existing spike artifacts for reuse versus starting a clean implementation; previous working demos and failing probe are both inputs.

### 10.7 Primary references used in this review

- Mobility House OCPP Python documentation, client and server examples: https://ocpp.readthedocs.io/en/stable/usage/client_side.html and https://ocpp.readthedocs.io/en/stable/usage/server_side.html
- RabbitMQ publisher confirms and consumer acknowledgements: https://www.rabbitmq.com/docs/confirms and https://www.rabbitmq.com/docs/reliability
- PostgreSQL partial indexes: https://www.postgresql.org/docs/current/indexes-partial.html

