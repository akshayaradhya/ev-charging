# Repository instructions

Read the README, `pyproject.toml` and relevant implementation before making changes. For Kubernetes changes, also read the [local Kubernetes guide](docs/kubernetes-local.md). Follow explicit user instructions and keep changes within the requested scope.

## Architecture and contracts

- The gateway owns station data, the session service owns charging sessions and the activity service owns its derived view. Access another service's data through its API or events, not its tables. Keep service layouts consistent where responsibilities overlap.
- Distinguish charger reports, connection observations and session state recorded by the session service, including device and platform timestamps. Check OCPP behavior against the installed schema or an authoritative specification; do not claim unverified interoperability.
- Enforce cross-process invariants with database constraints or transactions. A timeout, lost response or invalid response does not prove a state-changing operation failed. Keep idempotency records atomic with their mutations and test uncertain and concurrent outcomes.
- Preserve outbox transaction and consumer acknowledgement boundaries. Account for duplicate delivery and distinguish the asynchronous activity view from session state recorded by the session service. Consider existing data, queued events and stored retry responses when changing contracts.
- Change schemas through service-owned versioned migrations. Test applicable upgrades and data preservation; document behavior and limitations when persistence, retries, deployments or external contracts change.

## Implementation and verification

- Use clear names, explicit types and concise descriptions for changed code. Use named arguments where they clarify calls, and constants or enums for repeated contract values. Name background processes by their role.
- Validate external and upstream data at boundaries. Keep `Any`, casts and suppressions narrow; do not weaken Ruff or strict mypy settings. Follow structured logging conventions and do not log credentials or raw payloads.
- Add behavior-based tests for relevant boundaries, persistence, failures and concurrency. Use the isolated test database and broker. Run applicable checks from `.github/workflows/ci.yml`, include new packages in the checked paths, and report results and limitations.
- Keep Compose, Kubernetes and documentation aligned with changed behavior. Use disposable environments for destructive tests and preserve user data.
- Update this file when the user explicitly adopts or revises a lasting convention.

## Git workflow

For new work, use a descriptively named branch based on the intended target branch. Keep unrelated changes separate and verify the target worktree before merging.
