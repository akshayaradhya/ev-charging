# Station and protocol decisions

These are current local-demo decisions for station registration, connection and status. The [architecture checkpoint](architecture-checkpoint.md) records earlier proposals; [session design](session-slice.md) and [station activity](session-activity.md) describe the later session and event paths.

## Protocol and registration

The gateway supports a subset of OCPP 1.6 JSON over WebSocket using Mobility House `ocpp` 2.0.0. The WebSocket path is `/ocpp/{ocpp_identity}` and requires the `ocpp1.6` subprotocol. The implemented charger-initiated messages are `BootNotification`, `StatusNotification`, `Authorize`, `StartTransaction`, `MeterValues` and `StopTransaction`. See [session design](session-slice.md) for the supported transaction subset and response and failure behavior.

A station has a platform UUID and a unique operator-provided OCPP identity. Only registered identities can connect. Unknown identities and concurrent duplicate connections are rejected during the WebSocket handshake. Identity alone is not authentication. Registration cannot be disabled or deleted. Both API and charger transport are unauthenticated and unencrypted and are suitable only for a trusted local demo.

A fresh connection must boot before sending supported status or transaction messages. Boot requires vendor and model fields, returns Accepted and a 300-second interval, and does not store the metadata. Heartbeat is not implemented. A status report must target a registered positive physical connector; connector 0, the OCPP station-wide concept, is unsupported. Unsupported actions and invalid payloads receive library-generated OCPP errors. The simulator and gateway use the same protocol library, so their exchange is not an independent interoperability or full conformance test.

## Observations and persistence

Station and connector registration commits in one PostgreSQL transaction. The application records boot and status observations and applies station-owned versioned migrations at startup. A status report and its station outbox event commit before a successful response. Device timestamps, when supplied, and platform receipt times are retained; the latest received report wins even if its device timestamp is older. See [station activity](session-activity.md) for the asynchronous history and its limitations.

Connection state is the last socket observation or startup reconciliation recorded by this process. A clean disconnect records `disconnected`; at restart previously connected stations become `unknown` because the new process cannot establish the old socket's state. An abrupt crash may leave `connected` stored until restart. A disconnected or unknown station can retain its last reported connector status. No freshness threshold, heartbeat-based expiry or offline detection beyond socket closure is promised.

The duplicate connection guard is in memory and is safe only for one gateway process and event loop. Do not run multiple gateway processes or replicas. A disconnected device does not, by itself, cause its session to complete.
