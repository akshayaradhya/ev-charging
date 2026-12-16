"""Verify ownership transfer and isolation between service database roles."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine.url import make_url

from migrations.bootstrap import SERVICE_TABLES, bootstrap
from migrations.runner import Service, migrate
from session_service.models import StartSession
from session_service.service import start


def test_existing_data_and_service_permissions(
    isolated_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Transfer an existing schema, retain data and deny cross-service access."""
    services: tuple[Service, ...] = ("station", "session", "activity")
    for service in services:
        migrate(service=service)
    suffix: str = uuid4().hex
    roles: dict[str, str] = {service: f"test_{service}_{suffix}" for service in SERVICE_TABLES}
    schema: str = str(make_url(name_or_url=isolated_database).query["options"]).split("=")[1]
    station_id = uuid4()
    try:
        with psycopg.connect(conninfo=isolated_database) as conn:
            conn.execute(
                query="INSERT INTO stations (id, ocpp_identity) VALUES (%s, %s)",
                params=(station_id, "ownership-test"),
            )
            conn.execute(
                query="INSERT INTO charging_sessions "
                "(id, station_id, connector_id, state, started_at, meter_start_wh) "
                "VALUES (%s, %s, 1, 'active', now(), 100)",
                params=(uuid4(), station_id),
            )
            passwords: dict[str, str] = {service: "test-only" for service in roles}
            bootstrap(conn=conn, schema=schema, roles=roles, passwords=passwords)
            # Repeated setup is safe for already-transferred objects.
            bootstrap(conn=conn, schema=schema, roles=roles, passwords=passwords)
        for service in services:
            role_url: str = (
                make_url(name_or_url=isolated_database)
                .set(username=roles[service], password="test-only")
                .render_as_string(hide_password=False)
            )
            monkeypatch.setenv(name="DATABASE_URL", value=role_url)
            migrate(service=service)
        station_url: str = (
            make_url(name_or_url=isolated_database)
            .set(username=roles["station"], password="test-only")
            .render_as_string(hide_password=False)
        )
        with psycopg.connect(conninfo=station_url) as conn:
            row: tuple[Any, ...] | None = conn.execute(
                query="SELECT ocpp_identity FROM stations WHERE id = %s", params=(station_id,)
            ).fetchone()
            assert row == ("ownership-test",)
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(query="SELECT * FROM charging_sessions")
        session_url: str = (
            make_url(name_or_url=isolated_database)
            .set(username=roles["session"], password="test-only")
            .render_as_string(hide_password=False)
        )
        monkeypatch.setenv(name="DATABASE_URL", value=session_url)
        created = start(
            data=StartSession(
                station_id=station_id,
                connector_id=2,
                started_at=datetime.now(UTC),
                meter_start_wh=100,
                id_tag="unknown",
            )
        )
        assert created.transaction_id > 0
        with psycopg.connect(conninfo=session_url) as conn:
            count: tuple[int] | None = conn.execute(
                query="SELECT count(*) FROM charging_sessions"
            ).fetchone()
            assert count == (2,)
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(query="UPDATE stations SET connection_state = 'unknown'")
        activity_url: str = (
            make_url(name_or_url=isolated_database)
            .set(username=roles["activity"], password="test-only")
            .render_as_string(hide_password=False)
        )
        with psycopg.connect(conninfo=activity_url) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(query="SELECT * FROM session_outbox")
        # Ordinary setup must not change credentials for already-running services.
        passwords["station"] = "rotated-test-password"
        with psycopg.connect(conninfo=isolated_database) as conn:
            bootstrap(conn=conn, schema=schema, roles=roles, passwords=passwords)
        with psycopg.connect(conninfo=station_url) as conn:
            assert conn.execute(query="SELECT count(*) FROM stations").fetchone() == (1,)
        with psycopg.connect(conninfo=isolated_database) as conn:
            bootstrap(
                conn=conn, schema=schema, roles=roles, passwords=passwords, rotate_passwords=True
            )
        with pytest.raises(psycopg.OperationalError):
            psycopg.connect(conninfo=station_url)
        rotated_url: str = (
            make_url(name_or_url=station_url)
            .set(password="rotated-test-password")
            .render_as_string(hide_password=False)
        )
        with psycopg.connect(conninfo=rotated_url) as conn:
            assert conn.execute(query="SELECT count(*) FROM stations").fetchone() == (1,)
        with psycopg.connect(conninfo=session_url) as conn:
            assert conn.execute(query="SELECT count(*) FROM charging_sessions").fetchone() == (2,)
    finally:
        with psycopg.connect(conninfo=isolated_database, autocommit=True) as conn:
            for role in roles.values():
                exists: tuple[bool] | None = conn.execute(
                    query="SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s)",
                    params=(role,),
                ).fetchone()
                if exists is not None and exists[0]:
                    conn.execute(query=sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
                    conn.execute(query=sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def test_failed_setup_rolls_back_role_creation(isolated_database: str) -> None:
    """A setup failure does not leave a partially created service role."""
    role: str = f"test_failed_{uuid4().hex}"
    schema: str = str(make_url(name_or_url=isolated_database).query["options"]).split("=")[1]
    with pytest.raises(KeyError), psycopg.connect(conninfo=isolated_database) as conn:
        bootstrap(
            conn=conn,
            schema=schema,
            roles={"station": role, "unsupported": f"{role}_other"},
            passwords={"station": "test-only", "unsupported": "test-only"},
        )
    with psycopg.connect(conninfo=isolated_database) as conn:
        exists: tuple[bool] | None = conn.execute(
            query="SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s)", params=(role,)
        ).fetchone()
        assert exists == (False,)
