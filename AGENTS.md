# Repository instructions

Apply these conventions to new and changed code. Read `pyproject.toml` and the relevant README and design documentation before making changes. Explicit user instructions take precedence; do not expand a task solely to alter unrelated code.

## Python and readability

- Use clear names and structure code so a new reader can follow the request, protocol, business rule, persistence and response path. Keep service responsibilities and writes clear.
- Name background processes by their specific role, such as publisher or consumer.
- Name call arguments when the callable supports keyword arguments and the name clarifies the call. Retain positional arguments where required by an API, including positional-only and variadic arguments.
- Explicitly type function parameters, returns, class attributes and local variables, including meaningful intermediate values such as `charger: ChargePoint`. Use precise types where practical. Python does not support annotations directly on loop targets or `with ... as` bindings; use inference or a prior declaration where helpful.
- Validate external data at the appropriate boundary. Use typed Pydantic request and response models and useful field descriptions for operator-facing APIs when applicable. Type annotations alone do not perform runtime validation.
- Keep `Any`, casts, untyped third-party boundaries and checker suppressions narrow and justified. Validate runtime values when relying on their shape. Do not weaken Ruff or strict mypy settings to make a change pass.
- Give new or changed modules, classes and functions concise descriptions of their purpose, contract or important behavior. Comment non-obvious decisions and invariants rather than obvious syntax. Update the README or relevant walkthrough when behavior, setup or operational assumptions change.

## Domain and architecture

- Keep service layouts consistent where responsibilities overlap: separate application setup, HTTP routes, models and persistence. Introduce additional layers only when they have a clear responsibility.
- Preserve the distinction between device reports, connection observations and authoritative session state. Verify OCPP types, values and response semantics against the installed schema or an authoritative specification when changing protocol behavior. Document the supported subset; do not claim conformance or interoperability without evidence.
- When changes affect persistence, service ownership, concurrency, timeouts, retries or uncertain outcomes, document the resulting behavior and limitations. Return successful state-changing responses only after the appropriate decision is committed. Do not claim unverified reliability, security or deployment guarantees.
- See [the code walkthrough](docs/code-walkthrough.md), [first-slice decisions](docs/first-slice.md) and [session design](docs/session-slice.md) for the current implementation and its limitations. The [architecture checkpoint](docs/architecture-checkpoint.md) records the broader proposed roadmap.

## Verification and evolution

- Change existing database schemas through versioned migrations owned by the relevant service; test upgrades from the previous schema, including data preservation and failure behavior as appropriate.
- Add behavior-based tests when needed, including relevant service boundaries, persistence, failure or concurrency cases. Use the isolated test database for database-backed tests. Avoid tests that merely repeat implementation details.
- Run the applicable checks documented in the README, including Ruff, formatting, strict mypy and appropriate tests; include new packages in the checked paths. Report actual results and any limitations.
- When the user explicitly adopts or revises a lasting convention, update this file and affected documentation or configuration as appropriate. Keep rules focused and avoid turning one-off preferences into permanent standards.
