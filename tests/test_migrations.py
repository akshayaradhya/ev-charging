"""Verify fresh baselines and rejection of incompatible database histories."""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest
from alembic.util import CommandError
from psycopg import sql
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import ProgrammingError

from migrations.runner import Service, migrate


@pytest.fixture
def isolated_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Use a disposable schema in the isolated test database."""
    original_url: str = os.environ["DATABASE_URL"]
    schema: str = f"migration_test_{uuid4().hex}"
    with psycopg.connect(original_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {} ").format(sql.Identifier(schema)))
    scoped_url: str = (
        make_url(original_url)
        .update_query_dict({"options": f"-csearch_path={schema}"})
        .render_as_string(hide_password=False)
    )
    monkeypatch.setenv("DATABASE_URL", scoped_url)
    try:
        yield scoped_url
    finally:
        with psycopg.connect(original_url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_baselines_apply_once_with_concurrent_startups(isolated_database: str) -> None:
    """Concurrent runners serialize and create both complete service schemas once."""
    migrate("station")
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: migrate("session"), range(2)))
    migrate("station")
    with psycopg.connect(isolated_database) as conn:
        assert conn.execute("SELECT version_num FROM alembic_station_version").fetchone() == (
            "station_base_v2",
        )
        assert conn.execute("SELECT version_num FROM alembic_session_version").fetchone() == (
            "session_base_v2",
        )
        for relation in (
            "stations",
            "connectors",
            "charging_sessions",
            "session_meter_readings",
            "session_operations",
            "session_history_by_station",
            "one_active_session_per_connector",
        ):
            assert conn.execute("SELECT to_regclass(%s)", (relation,)).fetchone() == (relation,)


@pytest.mark.parametrize(("service", "old_revision"), [("station", "0001"), ("session", "0003")])
def test_old_revision_is_rejected_without_data_loss(
    isolated_database: str, service: Service, old_revision: str
) -> None:
    """Old revisions cannot be mistaken for the new baseline or silently rewritten."""
    version_table: str = f"alembic_{service}_version"
    with psycopg.connect(isolated_database) as conn:
        conn.execute(
            sql.SQL("CREATE TABLE {} (version_num VARCHAR(32) NOT NULL)").format(
                sql.Identifier(version_table)
            )
        )
        conn.execute(
            sql.SQL("INSERT INTO {} VALUES (%s)").format(sql.Identifier(version_table)),
            (old_revision,),
        )
        conn.execute("CREATE TABLE retained_data (value TEXT NOT NULL)")
        conn.execute("INSERT INTO retained_data VALUES ('keep')")
    with pytest.raises(CommandError, match="Can't locate revision"):
        migrate(service)
    with psycopg.connect(isolated_database) as conn:
        assert conn.execute("SELECT value FROM retained_data").fetchone() == ("keep",)
        assert conn.execute(
            sql.SQL("SELECT version_num FROM {}").format(sql.Identifier(version_table))
        ).fetchone() == (old_revision,)


def test_failed_fresh_baseline_rolls_back(isolated_database: str) -> None:
    """A conflicting unversioned table leaves no partial migration or version table."""
    with psycopg.connect(isolated_database) as conn:
        conn.execute("CREATE TABLE connectors (value TEXT)")
    with pytest.raises(ProgrammingError, match="already exists"):
        migrate("station")
    with psycopg.connect(isolated_database) as conn:
        assert conn.execute("SELECT to_regclass('stations')").fetchone() == (None,)
        assert conn.execute("SELECT to_regclass('alembic_station_version')").fetchone() == (None,)
        assert conn.execute("SELECT to_regclass('connectors')").fetchone() == ("connectors",)
