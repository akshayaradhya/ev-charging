# Database migrations

The station, session and activity services each have an independent Alembic history under `migrations/`. Their baseline and subsequent revisions create the current tables, constraints and indexes. On startup, each service applies pending revisions before becoming ready. A PostgreSQL transaction-level advisory lock serializes concurrent migration runners for that service. All three services use the same local database user; ownership is not enforced by database permissions.

This baseline replaces the earlier migration history and does not upgrade an existing database from that history or from the original unversioned schema. Old version identifiers are intentionally different from the new baseline identifiers, so startup fails rather than silently treating an old database as current. The application does not delete the old data. If the data matters, keep the volume and plan a data-preserving upgrade separately.

For a disposable local demo whose data you no longer need, `docker compose down -v` deletes the named demo database volume. After that, `docker compose up --build -d` creates a fresh database. **The deletion is irreversible without a backup.** Test containers use a separate temporary database.

For future schema changes, add a new revision to the owning service rather than editing an applied baseline. Test upgrades from the previous revision, including data preservation and failure behavior where appropriate. The initial revisions do not provide destructive downgrades; restore a tested backup if needed. Startup migrations are intended for the local demo; a production deployment needs a separate backup, privileges, migration rollout and locking plan.

The station revision `station_ocpp_id` renames `identity` to `ocpp_identity` without replacing station records or changing their UUIDs. The operator API now uses `ocpp_identity`; clients sending `identity` must update.

The session outbox revision upgrades `session_base_v2` in place without backfilling historical events. The activity service initializes its own independent projection history.

The station outbox revision preserves existing observations without backfilling history; the activity station-events revision retains existing session entries and adds fields for gateway observations.
