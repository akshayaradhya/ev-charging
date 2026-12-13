"""Shared isolated database fixtures."""

import os
from collections.abc import Iterator
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine.url import make_url


@pytest.fixture
def isolated_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Use a disposable schema in the isolated test database."""
    original_url: str = os.environ["DATABASE_URL"]
    schema: str = f"migration_test_{uuid4().hex}"
    with psycopg.connect(conninfo=original_url, autocommit=True) as conn:
        conn.execute(query=sql.SQL(obj="CREATE SCHEMA {} ").format(sql.Identifier(schema)))
    scoped_url: str = (
        make_url(name_or_url=original_url)
        .update_query_dict({"options": f"-csearch_path={schema}"})
        .render_as_string(hide_password=False)
    )
    monkeypatch.setenv(name="DATABASE_URL", value=scoped_url)
    try:
        yield scoped_url
    finally:
        with psycopg.connect(conninfo=original_url, autocommit=True) as conn:
            conn.execute(query=sql.SQL(obj="DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
