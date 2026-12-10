"""Explicitly baseline a verified database created before migrations existed."""

import argparse
import os

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import URL, make_url

from migrations.runner import LOCK_IDS, Service, stamp_legacy


def main() -> None:
    """Stamp the legacy revision only after the operator explicitly confirms it."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=("station", "session"))
    parser.add_argument(
        "--verified-legacy-schema",
        action="store_true",
        required=True,
        help="Confirm that the schema and backup were verified as documented.",
    )
    args: argparse.Namespace = parser.parse_args()
    service: Service = args.service
    url: URL = make_url(os.environ["DATABASE_URL"]).set(drivername="postgresql+psycopg")
    engine: Engine = create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": LOCK_IDS[service]}
            )
            version_table: str = f"alembic_{service}_version"
            if connection.execute(
                text("SELECT to_regclass(:name)"), {"name": version_table}
            ).scalar():
                raise RuntimeError("migration version table already exists; refusing to stamp")
            tables: tuple[str, ...] = (
                ("stations", "connectors")
                if service == "station"
                else ("charging_sessions", "session_meter_readings")
            )
            for table in tables:
                if not connection.execute(
                    text("SELECT to_regclass(:name)"), {"name": table}
                ).scalar():
                    raise RuntimeError(f"missing legacy table {table}; refusing to stamp")
            stamp_legacy(service, connection)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
