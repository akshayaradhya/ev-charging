# Repository instructions

Apply these conventions to new and changed code. Read `pyproject.toml` and the relevant README and design documentation before making changes. Explicit user instructions take precedence; do not expand a task solely to alter unrelated code.

## Python and readability

- Use clear names and structure code so a new reader can follow the request, protocol, business rule, persistence and response path. Keep service responsibilities and writes clear.
- Name background processes by their specific role, such as publisher or consumer.
- Use named constants or existing enums for repeated values that represent the same contract or policy. Keep service-owned concepts within their boundary and preserve external values when refactoring.
- Name call arguments when the callable supports keyword arguments and the name clarifies the call. Retain positional arguments where required by an API, including positional-only and variadic arguments.
- Explicitly type function parameters, returns, class attributes and local variables, including meaningful intermediate values such as `charger: ChargePoint`. Use precise types where practical. Python does not support annotations directly on loop targets or `with ... as` bindings; use inference or a prior declaration where helpful.
- Validate external and upstream data at the appropriate boundary. Use typed Pydantic request and response models and useful field descriptions for operator-facing APIs when applicable. Type annotations alone do not perform runtime validation. Distinguish confirmed missing resources or rejected requests from unavailable, malformed or unexpected upstream responses.
- Keep `Any`, casts, untyped third-party boundaries and checker suppressions narrow and justified. Validate runtime values when relying on their shape. Do not weaken Ruff or strict mypy settings to make a change pass.
- Give new or changed modules, classes and functions concise descriptions of their purpose, contract or important behavior. Comment non-obvious decisions and invariants rather than obvious syntax.
- Use the existing structured logging conventions and include useful correlation identifiers where available; do not log credentials, raw protocol messages or request payloads.

## Domain and architecture

- Keep service layouts consistent where responsibilities overlap: separate application setup, HTTP routes, models and persistence. Introduce additional layers only when they have a clear responsibility.
- Keep service-owned tables, writes and migrations with their owner; access another service's data through its API or events rather than directly through its tables. Explicit administrative setup and isolated tests may operate across ownership boundaries. Share contracts or infrastructure only when their ownership and purpose are clear.
- Preserve the distinction between device reports, connection observations and authoritative session state, including device and platform timestamps. Verify OCPP types, values and response semantics against the installed schema or an authoritative specification when changing protocol behavior. Document the supported subset; do not claim conformance or interoperability without evidence.
- Enforce invariants subject to concurrent writes at the appropriate shared boundary, using database constraints or transactions where needed. Do not rely on a process-local check for a cross-process guarantee.
- When changes affect persistence, service ownership, concurrency, timeouts, retries or uncertain outcomes, document the resulting behavior and limitations. Return successful state-changing responses only after the appropriate decision is committed. Do not claim unverified reliability, security or deployment guarantees.
- Do not infer that a state-changing request failed from a timeout, lost response or invalid response. When adding retries or idempotency, define the operation's identity and scope and test relevant concurrent and uncertain outcomes. Commit any idempotency record atomically with its mutation.
- When changing event publication or consumption, preserve the transaction and acknowledgement boundaries, account for duplicate delivery, and test relevant failure and compatibility cases. Keep derived views distinguishable from authoritative state.
- When changing persisted or exchanged contracts, consider existing data, queued events, stored retry responses and mixed-version deployments. Test the applicable compatibility or failure paths, and document required rollout order or unsupported upgrades.
- See [the code walkthrough](docs/code-walkthrough.md), [first-slice decisions](docs/first-slice.md) and [session design](docs/session-slice.md) for the current implementation and its limitations. The [architecture checkpoint](docs/architecture-checkpoint.md) records the broader proposed roadmap.

## Verification and evolution

- Change existing database schemas through versioned migrations owned by the relevant service; test upgrades from the previous schema, including data preservation and failure behavior as appropriate.
- Add behavior-based tests when needed, including relevant service boundaries, persistence, failure or concurrency cases. Use the isolated test database and broker for tests that need them. Avoid tests that merely repeat implementation details.
- Run the applicable checks documented in the README, including Ruff, formatting, strict mypy and appropriate tests; include new packages in the checked paths. Report actual results and any limitations.
- When changing deployment or startup behavior, update the affected Compose and Kubernetes configurations, documentation and checks as applicable. Exercise the relevant local deployment path when possible and report what was not verified. Preserve user data and use disposable environments for destructive tests.
- Keep documentation aligned with implemented behavior and tested deployment paths. Distinguish current capabilities from proposals and state the scope of reliability, interoperability and security claims. Update the README or relevant walkthrough when behavior, setup or operational assumptions change.
- When the user explicitly adopts or revises a lasting convention, update this file and affected documentation or configuration as appropriate. Keep rules focused and avoid turning one-off preferences into permanent standards.

## Git workflow

- For new work, use a descriptively named branch based on the intended target branch. Keep unrelated changes separate and verify the target worktree before merging.
