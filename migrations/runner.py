"""Run each service's Alembic migration history under a PostgreSQL lock."""

import os
from pathlib import Path
from typing import Literal

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import URL, make_url

Service = Literal["station", "session", "activity"]
MIGRATIONS_ROOT: Path = Path(__file__).parent
LOCK_IDS: dict[Service, int] = {"station": 1730001, "session": 1730002, "activity": 1730003}


def migrate(service: Service) -> None:
    """Apply pending revisions atomically and serialize concurrent service startups."""
    url: URL = make_url(name_or_url=os.environ["DATABASE_URL"]).set(drivername="postgresql+psycopg")
    engine: Engine = create_engine(url=url, pool_pre_ping=True)
    config: Config = Config()
    config.set_main_option(name="script_location", value=str(MIGRATIONS_ROOT / service))
    try:
        with engine.begin() as connection:
            connection.execute(
                statement=text(text="SELECT pg_advisory_xact_lock(:lock_id)"),
                parameters={"lock_id": LOCK_IDS[service]},
            )
            config.attributes["connection"] = connection
            command.upgrade(config=config, revision="head")
    finally:
        engine.dispose()
