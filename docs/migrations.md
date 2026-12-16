# Database migrations

The station, session and activity services each have an independent Alembic history under `migrations/`. Their baseline and subsequent revisions create the current tables, constraints and indexes. On startup, each service applies pending revisions before becoming ready. A PostgreSQL transaction-level advisory lock serializes concurrent migration runners for that service. The local database setup creates separate station, session and activity roles and transfers known existing tables to their owners before service migrations run. Each service and its associated publisher or consumer use the corresponding role.


## Local role setup and upgrades

Compose runs the `database-setup` process with the local PostgreSQL administrator before the application processes. It creates the three service roles, assigns existing service tables and their owned sequences to the corresponding role, and grants the roles access to create migration objects in the shared `public` schema. Kubernetes runs the same setup as the `database-ownership` Job. Each service runs its own migrations with its service role. The station and session publishers use their owner's role; the activity API and consumer share the activity role.

Ordinary Compose setup creates passwords for new roles but leaves existing passwords unchanged, including when starting a simulator. To change the demo passwords, update both the setup and workload credentials in `compose.yaml`, then stop the application workloads and explicitly rotate the passwords before restarting them:

```sh
docker compose stop app session publisher station-publisher activity activity-consumer
docker compose up -d --wait db
docker compose run --build --rm --no-deps database-setup python -m migrations.bootstrap --rotate-passwords
docker compose up -d
```

This interrupts connected chargers and retains the named volumes. If the configured credentials differ from an existing role's password, ordinary startup does not reconcile them; use the coordinated rotation above. The Kubernetes setup Job explicitly rotates existing role passwords and must be run only before workloads start or after they have been stopped, as described in the [local Kubernetes guide](kubernetes-local.md).

For an existing Compose database, stop the old application processes first with `docker compose down` (without `-v`), then run `docker compose up --build -d`. This interrupts chargers but preserves the named volumes. The setup transfers known existing tables in one transaction; a failure rolls back its changes and blocks the Compose services from starting. Unknown or older unsupported schemas still require a separate migration plan. For Kubernetes, follow the coordinated upgrade in the [local Kubernetes guide](kubernetes-local.md). Back up data before any upgrade where loss would matter.

The role credentials are separate but published in local configuration, and the setup process has administrative credentials. These are demonstration controls against accidental cross-service table access, not a security boundary for untrusted users or production secrets. The services share one database, schema and PostgreSQL instance; they also retain schema creation privileges for their migrations. This does not provide separate availability, resource isolation or protection from a database administrator.

This baseline replaces the earlier migration history and does not upgrade an existing database from that history or from the original unversioned schema. Old version identifiers are intentionally different from the new baseline identifiers, so startup fails rather than silently treating an old database as current. The application does not delete the old data. If the data matters, keep the volume and plan a data-preserving upgrade separately.

For a disposable local demo whose data you no longer need, `docker compose down -v` deletes the named demo database volume. After that, `docker compose up --build -d` creates a fresh database. **The deletion is irreversible without a backup.** Test containers use a separate temporary database.

For future schema changes, add a new revision to the owning service rather than editing an applied baseline. Test upgrades from the previous revision, including data preservation and failure behavior where appropriate. The initial revisions do not provide destructive downgrades; restore a tested backup if needed. Startup migrations are intended for the local demo; a production deployment needs a separate backup, privileges, migration rollout and locking plan.

The station revision `station_ocpp_id` renames `identity` to `ocpp_identity` without replacing station records or changing their UUIDs. The operator API now uses `ocpp_identity`; clients sending `identity` must update.

The session outbox revision upgrades `session_base_v2` in place without backfilling historical events. The activity service initializes its own independent projection history.

The station outbox revision preserves existing observations without backfilling history; the activity station-events revision retains existing session entries and adds fields for gateway observations.
