"""Exercise upgrades from the pre-migration schema on isolated PostgreSQL schemas."""

import os
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import ProgrammingError

from migrations.runner import migrate


@pytest.fixture
def legacy_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Create a uniquely named disposable schema containing the old service tables."""
    original_url: str = os.environ["DATABASE_URL"]
    schema: str = f"migration_test_{uuid4().hex}"
    with psycopg.connect(original_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    scoped_url: str = (
        make_url(original_url)
        .update_query_dict({"options": f"-csearch_path={schema}"})
        .render_as_string(hide_password=False)
    )
    monkeypatch.setenv("DATABASE_URL", scoped_url)
    try:
        with psycopg.connect(scoped_url) as conn:
            conn.execute("""CREATE TABLE stations (
                id UUID PRIMARY KEY, identity VARCHAR(100) NOT NULL UNIQUE,
                boot_at TIMESTAMPTZ, connection_state TEXT NOT NULL DEFAULT 'unknown',
                connection_observed_at TIMESTAMPTZ)""")
            conn.execute("""CREATE TABLE connectors (
                station_id UUID NOT NULL REFERENCES stations(id),
                connector_id INTEGER NOT NULL CHECK (connector_id > 0),
                status TEXT, error_code TEXT, device_timestamp TIMESTAMPTZ,
                received_at TIMESTAMPTZ, PRIMARY KEY (station_id, connector_id))""")
            conn.execute("""CREATE TABLE charging_sessions (
                id UUID PRIMARY KEY, transaction_id SERIAL UNIQUE NOT NULL,
                station_id UUID NOT NULL, connector_id INTEGER NOT NULL CHECK (connector_id > 0),
                state TEXT NOT NULL CHECK (state IN ('active', 'completed')),
                started_at TIMESTAMPTZ NOT NULL,
                meter_start_wh BIGINT NOT NULL CHECK (meter_start_wh >= 0),
                stopped_at TIMESTAMPTZ, meter_stop_wh BIGINT,
                CHECK ((state = 'active' AND stopped_at IS NULL AND meter_stop_wh IS NULL) OR
                       (state = 'completed' AND stopped_at IS NOT NULL
                        AND meter_stop_wh IS NOT NULL)))""")
            conn.execute("""CREATE UNIQUE INDEX one_active_session_per_connector
                ON charging_sessions (station_id, connector_id) WHERE state = 'active'""")
            conn.execute("""CREATE TABLE session_meter_readings (
                id BIGSERIAL PRIMARY KEY, session_id UUID NOT NULL REFERENCES charging_sessions(id),
                observed_at TIMESTAMPTZ NOT NULL, received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                energy_wh BIGINT NOT NULL CHECK (energy_wh >= 0))""")
        yield scoped_url
    finally:
        with psycopg.connect(original_url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_upgrade_legacy_schema_without_losing_data(legacy_database: str) -> None:
    """Reject automatic adoption, baseline explicitly, then apply the next revision."""
    station_id: UUID = uuid4()
    session_id: UUID = uuid4()
    with psycopg.connect(legacy_database) as conn:
        conn.execute("INSERT INTO stations (id, identity) VALUES (%s, %s)", (station_id, "legacy"))
        conn.execute(
            "INSERT INTO connectors (station_id, connector_id) VALUES (%s, 1)", (station_id,)
        )
        conn.execute(
            """INSERT INTO charging_sessions (id, station_id, connector_id, state,
            started_at, meter_start_wh, stopped_at, meter_stop_wh)
            VALUES (%s, %s, 1, 'completed', '2026-01-01T00:00:00Z', 10000,
                    '2026-01-01T01:00:00Z', 13500)""",
            (session_id, station_id),
        )
    with pytest.raises(ProgrammingError, match="already exists"):
        migrate("station")
    with psycopg.connect(legacy_database) as conn:
        assert conn.execute("SELECT to_regclass('alembic_station_version')").fetchone() == (None,)
    for service in ("station", "session"):
        subprocess.run(
            [sys.executable, "-m", "migrations", service, "--verified-legacy-schema"],
            check=True,
            timeout=30,
        )
    # A failed revision must leave both the previous version and data intact.
    with psycopg.connect(legacy_database) as conn:
        conn.execute("CREATE INDEX session_history_by_station ON charging_sessions (id)")
    with pytest.raises(ProgrammingError, match="already exists"):
        migrate("session")
    with psycopg.connect(legacy_database) as conn:
        assert conn.execute("SELECT version_num FROM alembic_session_version").fetchone() == (
            "0001",
        )
        assert conn.execute("SELECT COUNT(*) FROM charging_sessions").fetchone() == (1,)
        conn.execute("DROP INDEX session_history_by_station")
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: migrate("session"), range(2)))
    migrate("station")
    with psycopg.connect(legacy_database) as conn:
        assert conn.execute(
            "SELECT identity FROM stations WHERE id = %s", (station_id,)
        ).fetchone() == ("legacy",)
        assert conn.execute(
            "SELECT meter_stop_wh - meter_start_wh FROM charging_sessions WHERE id = %s",
            (session_id,),
        ).fetchone() == (3500,)
        assert conn.execute("SELECT version_num FROM alembic_session_version").fetchone() == (
            "0003",
        )
        index: tuple[Any, ...] | None = conn.execute(
            "SELECT to_regclass('session_history_by_station')"
        ).fetchone()
        assert index is not None and index[0] is not None
        rows: list[tuple[Any, ...]] = conn.execute(
            "SELECT version_num FROM alembic_station_version"
        ).fetchall()
        assert rows == [("0001",)]
