"""Startup migration and connection reconciliation for the station service."""

from common.db import connect
from migrations.runner import migrate


def initialize() -> None:
    """Migrate the registry and mark previous live connections as unknown."""
    migrate(service="station")
    with connect() as conn:
        # A previous process cannot prove a socket is still connected after restart.
        conn.execute(
            query="""UPDATE stations SET connection_state = 'unknown',
                        connection_observed_at = now() WHERE connection_state = 'connected'"""
        )
