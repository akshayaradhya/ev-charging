"""Verify fresh baselines and rejection of incompatible database histories."""

from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from alembic.util import CommandError
from psycopg import sql
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import ProgrammingError

from migrations.runner import MIGRATIONS_ROOT, Service, migrate


def test_baselines_apply_once_with_concurrent_startups(isolated_database: str) -> None:
    """Concurrent runners serialize and create both complete service schemas once."""
    migrate(service="station")
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: migrate(service="session"), range(2)))
    migrate(service="station")
    with psycopg.connect(conninfo=isolated_database) as conn:
        assert conn.execute(query="SELECT version_num FROM alembic_station_version").fetchone() == (
            "station_activity_outbox",
        )
        assert conn.execute(query="SELECT version_num FROM alembic_session_version").fetchone() == (
            "session_charging_tags",
        )
        for relation in (
            "stations",
            "connectors",
            "charging_sessions",
            "session_meter_readings",
            "session_operations",
            "session_outbox",
            "station_outbox",
            "session_history_by_station",
            "one_active_session_per_connector",
        ):
            assert conn.execute(query="SELECT to_regclass(%s)", params=(relation,)).fetchone() == (
                relation,
            )


@pytest.mark.parametrize(
    argnames=("service", "old_revision"), argvalues=[("station", "0001"), ("session", "0003")]
)
def test_old_revision_is_rejected_without_data_loss(
    isolated_database: str, service: Service, old_revision: str
) -> None:
    """Old revisions cannot be mistaken for the new baseline or silently rewritten."""
    version_table: str = f"alembic_{service}_version"
    with psycopg.connect(conninfo=isolated_database) as conn:
        conn.execute(
            query=sql.SQL(obj="CREATE TABLE {} (version_num VARCHAR(32) NOT NULL)").format(
                sql.Identifier(version_table)
            )
        )
        conn.execute(
            query=sql.SQL(obj="INSERT INTO {} VALUES (%s)").format(sql.Identifier(version_table)),
            params=(old_revision,),
        )
        conn.execute(query="CREATE TABLE retained_data (value TEXT NOT NULL)")
        conn.execute(query="INSERT INTO retained_data VALUES ('keep')")
    with pytest.raises(expected_exception=CommandError, match="Can't locate revision"):
        migrate(service=service)
    with psycopg.connect(conninfo=isolated_database) as conn:
        assert conn.execute(query="SELECT value FROM retained_data").fetchone() == ("keep",)
        assert conn.execute(
            query=sql.SQL(obj="SELECT version_num FROM {}").format(sql.Identifier(version_table))
        ).fetchone() == (old_revision,)


def test_failed_fresh_baseline_rolls_back(isolated_database: str) -> None:
    """A conflicting unversioned table leaves no partial migration or version table."""
    with psycopg.connect(conninfo=isolated_database) as conn:
        conn.execute(query="CREATE TABLE connectors (value TEXT)")
    with pytest.raises(expected_exception=ProgrammingError, match="already exists"):
        migrate(service="station")
    with psycopg.connect(conninfo=isolated_database) as conn:
        assert conn.execute(query="SELECT to_regclass('stations')").fetchone() == (None,)
        assert conn.execute(query="SELECT to_regclass('alembic_station_version')").fetchone() == (
            None,
        )
        assert conn.execute(query="SELECT to_regclass('connectors')").fetchone() == ("connectors",)


def test_station_identity_rename_preserves_existing_registration(isolated_database: str) -> None:
    """Upgrade an existing baseline without changing its station or connector."""
    engine: Engine = create_engine(
        url=make_url(name_or_url=isolated_database).set(drivername="postgresql+psycopg")
    )
    config: Config = Config()
    config.set_main_option(name="script_location", value=str(MIGRATIONS_ROOT / "station"))
    station_id: UUID = uuid4()
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config=config, revision="station_base_v2")
            connection.execute(
                statement=text(text="INSERT INTO stations (id, identity) VALUES (:id, :identity)"),
                parameters={"id": station_id, "identity": "demo-1"},
            )
            connection.execute(
                statement=text(
                    text="INSERT INTO connectors (station_id, connector_id) VALUES (:id, 1)"
                ),
                parameters={"id": station_id},
            )
        migrate(service="station")
        with engine.connect() as connection:
            row: object = connection.execute(
                statement=text(text="SELECT id, ocpp_identity FROM stations WHERE id = :id"),
                parameters={"id": station_id},
            ).one()
            assert row is not None
            assert row == (station_id, "demo-1")
            assert (
                connection.execute(
                    statement=text(text="SELECT COUNT(*) FROM connectors")
                ).scalar_one()
                == 1
            )
    finally:
        engine.dispose()


def test_session_outbox_upgrade_preserves_sessions(isolated_database: str) -> None:
    """An existing session survives the upgrade to the activity outbox."""
    engine: Engine = create_engine(
        url=make_url(name_or_url=isolated_database).set(drivername="postgresql+psycopg")
    )
    config: Config = Config()
    config.set_main_option(name="script_location", value=str(MIGRATIONS_ROOT / "session"))
    session_id: UUID = uuid4()
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config=config, revision="session_base_v2")
            connection.execute(
                statement=text(
                    text="INSERT INTO charging_sessions "
                    "(id, station_id, connector_id, state, started_at, meter_start_wh) "
                    "VALUES (:id, :station, 1, 'active', now(), 10)"
                ),
                parameters={"id": session_id, "station": uuid4()},
            )
        migrate(service="session")
        with engine.connect() as connection:
            assert (
                connection.execute(
                    statement=text(
                        text="SELECT meter_start_wh FROM charging_sessions WHERE id = :id"
                    ),
                    parameters={"id": session_id},
                ).scalar_one()
                == 10
            )
            assert (
                connection.execute(
                    statement=text(text="SELECT count(*) FROM session_outbox")
                ).scalar_one()
                == 0
            )
    finally:
        engine.dispose()


def test_activity_upgrade_preserves_existing_event(isolated_database: str) -> None:
    """Existing session activity survives the station-observation upgrade."""
    engine: Engine = create_engine(
        url=make_url(name_or_url=isolated_database).set(drivername="postgresql+psycopg")
    )
    config: Config = Config()
    config.set_main_option(name="script_location", value=str(MIGRATIONS_ROOT / "activity"))
    event_id: UUID = uuid4()
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config=config, revision="activity_base")
            connection.execute(
                statement=text(
                    text="INSERT INTO session_activity (event_id, event_type, session_id, "
                    "transaction_id, station_id, connector_id, occurred_at) "
                    "VALUES (:id, 'session.started', :session, 1, :station, 1, now())"
                ),
                parameters={"id": event_id, "session": uuid4(), "station": uuid4()},
            )
        migrate(service="activity")
        with engine.connect() as connection:
            row = connection.execute(
                statement=text(
                    text="SELECT event_type, source, authorization_status "
                    "FROM session_activity WHERE event_id = :id"
                ),
                parameters={"id": event_id},
            ).one()
            assert row == ("session.started", "session-service", None)
    finally:
        engine.dispose()


def test_station_outbox_upgrade_preserves_observations(isolated_database: str) -> None:
    """The outbox migration retains existing registrations and connector reports."""
    engine: Engine = create_engine(
        url=make_url(name_or_url=isolated_database).set(drivername="postgresql+psycopg")
    )
    config: Config = Config()
    config.set_main_option(name="script_location", value=str(MIGRATIONS_ROOT / "station"))
    station_id: UUID = uuid4()
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config=config, revision="station_ocpp_id")
            connection.execute(
                statement=text(text="INSERT INTO stations (id, ocpp_identity) VALUES (:id, 'old')"),
                parameters={"id": station_id},
            )
            connection.execute(
                statement=text(
                    text="INSERT INTO connectors (station_id, connector_id, status) "
                    "VALUES (:id, 1, 'Available')"
                ),
                parameters={"id": station_id},
            )
        migrate(service="station")
        with engine.connect() as connection:
            assert (
                connection.execute(
                    statement=text(text="SELECT status FROM connectors WHERE station_id = :id"),
                    parameters={"id": station_id},
                ).scalar_one()
                == "Available"
            )
            assert (
                connection.execute(
                    statement=text(text="SELECT count(*) FROM station_outbox")
                ).scalar_one()
                == 0
            )
    finally:
        engine.dispose()


def test_charging_tags_upgrade_preserves_sessions(isolated_database: str) -> None:
    """Adding charging permissions retains sessions from the previous revision."""
    engine: Engine = create_engine(
        url=make_url(name_or_url=isolated_database).set(drivername="postgresql+psycopg")
    )
    config: Config = Config()
    config.set_main_option(name="script_location", value=str(MIGRATIONS_ROOT / "session"))
    session_id: UUID = uuid4()
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config=config, revision="session_activity_outbox")
            connection.execute(
                statement=text(
                    text="INSERT INTO charging_sessions "
                    "(id, station_id, connector_id, state, started_at, meter_start_wh) "
                    "VALUES (:id, :station, 1, 'active', now(), 10)"
                ),
                parameters={"id": session_id, "station": uuid4()},
            )
        migrate(service="session")
        with engine.connect() as connection:
            assert (
                connection.execute(
                    statement=text(
                        text="SELECT meter_start_wh FROM charging_sessions WHERE id = :id"
                    ),
                    parameters={"id": session_id},
                ).scalar_one()
                == 10
            )
            assert (
                connection.execute(
                    statement=text(text="SELECT count(*) FROM charging_tags")
                ).scalar_one()
                == 0
            )
            assert (
                connection.execute(
                    statement=text(
                        text="SELECT authorization_status FROM charging_sessions WHERE id = :id"
                    ),
                    parameters={"id": session_id},
                ).scalar_one()
                == "not_checked"
            )
    finally:
        engine.dispose()


def test_activity_authorization_upgrade_preserves_previous_rows(isolated_database: str) -> None:
    """The previous activity schema upgrades without inventing a tag decision."""
    engine: Engine = create_engine(
        url=make_url(name_or_url=isolated_database).set(drivername="postgresql+psycopg")
    )
    config: Config = Config()
    config.set_main_option(name="script_location", value=str(MIGRATIONS_ROOT / "activity"))
    event_id: UUID = uuid4()
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config=config, revision="activity_station_events")
            connection.execute(
                statement=text(
                    text="INSERT INTO session_activity (event_id, event_type, session_id, "
                    "transaction_id, station_id, connector_id, occurred_at, source) "
                    "VALUES (:id, 'session.started', :session, 1, :station, 1, now(), "
                    "'session-service')"
                ),
                parameters={"id": event_id, "session": uuid4(), "station": uuid4()},
            )
        migrate(service="activity")
        with engine.connect() as connection:
            row = connection.execute(
                statement=text(
                    text="SELECT event_type, authorization_status FROM session_activity "
                    "WHERE event_id = :id"
                ),
                parameters={"id": event_id},
            ).one()
            assert row == ("session.started", None)
    finally:
        engine.dispose()
