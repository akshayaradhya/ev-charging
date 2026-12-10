# Database migrations

The station and session services have independent Alembic revision histories in `migrations/station/versions` and `migrations/session/versions`. Each service applies pending revisions during startup, before becoming ready. A PostgreSQL transaction-level advisory lock serializes competing migration runners for the same service; the revision changes and version update commit together. Both services still use the same local database user, so table ownership is not enforced by credentials.

For a fresh database, `docker compose up --build -d` creates both schemas through the migrations. To change a schema, add a new revision to the owning service's history rather than editing an applied revision. Test upgrades using data from the previous schema, including failure and rollback behavior where appropriate. Session revision `0002` adds an index for station history queries; `0003` creates the internal operation ledger used for safe retries. The initial revisions deliberately do not provide destructive downgrades; restore a tested backup if necessary. Startup migrations are suitable for this local demo; production deployments need their own backup, privileges, migration rollout and locking plan.

## Existing unversioned local database

The previous implementation created tables at startup without recording a schema version. The new initial migrations **fail** if those unversioned tables exist: `CREATE TABLE` reporting an existing relation is intentional. This avoids silently claiming an unknown schema matches revision `0001`. Your existing data is not deleted. Do not run the following baseline step unless you have verified the database and are willing to make this change.

1. Stop the app and session services, leave PostgreSQL running, and make a backup outside the repository:

   ```sh
   docker compose stop app session
   docker compose up -d db
   docker compose exec -T db pg_dump -U charging -d charging -Fc > /tmp/ev-charging-before-migrations.dump
   ```

   Confirm that the backup file exists and restore it into a separate PostgreSQL database to verify it before relying on it. Store any retained backup somewhere suitable for its data sensitivity.

2. Inspect the current schema and compare **all columns, types, defaults, constraints and indexes** to both `0001_initial.py` revision files. The schema dump can be viewed with:

   ```sh
   docker compose exec -T db pg_dump -U charging -d charging --schema-only
   ```

   This manual comparison is required. The baseline command checks only that the expected tables exist and that its migration version table does not; it **does not** establish schema equivalence. If the schema differs, stop and plan a migration for the actual schema rather than stamping it.

3. If the schema matches the previous implementation, build the new image and explicitly record each verified baseline:

   ```sh
   docker compose build session
   docker compose run --rm --no-deps session python -m migrations station --verified-legacy-schema
   docker compose run --rm --no-deps session python -m migrations session --verified-legacy-schema
   docker compose up --build -d
   ```

   Each baseline operation is separate. If one fails, inspect the database and resolve the issue before continuing; do not remove a version table to force it through. On startup, the session service applies revisions `0002` and `0003` and the app and session service retain their existing data.

The migration test builds the actual prior table definitions in a uniquely named schema on the isolated test database. It demonstrates that automatic adoption fails, data survives explicit baselining and revisions `0002` and `0003`, a failed revision rolls back, and simultaneous migration attempts are serialized. The live demo database is not modified by that test.
