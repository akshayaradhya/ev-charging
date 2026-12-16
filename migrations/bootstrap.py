"""Assign local database objects to the services that own their migrations."""

import argparse
import os
from typing import Any

import psycopg
from psycopg import sql

SERVICE_TABLES: dict[str, tuple[str, ...]] = {
    "station": ("stations", "connectors", "station_outbox", "alembic_station_version"),
    "session": (
        "charging_sessions",
        "session_meter_readings",
        "session_operations",
        "session_outbox",
        "charging_tags",
        "alembic_session_version",
    ),
    "activity": ("session_activity", "alembic_activity_version"),
}


def bootstrap(
    conn: psycopg.Connection[Any],
    schema: str,
    roles: dict[str, str],
    passwords: dict[str, str],
    rotate_passwords: bool = False,
) -> None:
    """Create local roles and transfer known tables, in the caller's transaction."""
    conn.execute(query="SELECT pg_advisory_xact_lock(%s)", params=(1730000,))
    conn.execute(
        query=sql.SQL("REVOKE CREATE ON SCHEMA {} FROM PUBLIC").format(sql.Identifier(schema))
    )
    for service, role in roles.items():
        exists: tuple[bool] | None = conn.execute(
            query="SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s)", params=(role,)
        ).fetchone()
        if exists is None:
            raise RuntimeError("could not check database role")
        if not exists[0]:
            conn.execute(query=sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(role)))
        # Existing passwords change only during an explicitly coordinated rotation.
        conn.execute(
            query=sql.SQL(
                "ALTER ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION"
            ).format(sql.Identifier(role))
        )
        if not exists[0] or rotate_passwords:
            conn.execute(
                query=sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(passwords[service])
                )
            )
        conn.execute(
            query=sql.SQL("GRANT USAGE, CREATE ON SCHEMA {} TO {}").format(
                sql.Identifier(schema), sql.Identifier(role)
            )
        )
        for table in SERVICE_TABLES[service]:
            found: tuple[str] | None = conn.execute(
                query="SELECT pg_get_userbyid(c.relowner) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = %s AND c.relname = %s AND c.relkind IN ('r', 'p')",
                params=(schema, table),
            ).fetchone()
            if found is not None and found[0] != role:
                conn.execute(
                    query=sql.SQL("ALTER TABLE {}.{} OWNER TO {}").format(
                        sql.Identifier(schema), sql.Identifier(table), sql.Identifier(role)
                    )
                )


def main() -> None:
    """Prepare the local database before service migrations or application startup."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rotate-passwords",
        action="store_true",
        help="Replace existing service role passwords; stop application workloads first.",
    )
    args: argparse.Namespace = parser.parse_args()
    with psycopg.connect(conninfo=os.environ["DATABASE_URL"]) as conn:
        bootstrap(
            conn=conn,
            schema="public",
            roles={name: f"charging_{name}" for name in SERVICE_TABLES},
            passwords={
                name: os.environ[f"{name.upper()}_DATABASE_PASSWORD"] for name in SERVICE_TABLES
            },
            rotate_passwords=args.rotate_passwords,
        )


if __name__ == "__main__":
    main()
