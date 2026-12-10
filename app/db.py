"""PostgreSQL connections and startup reconciliation for the station service."""

import os
from typing import Any

import psycopg
from psycopg.rows import dict_row

from migrations.runner import migrate


def connect() -> psycopg.Connection[dict[str, Any]]:
    """Open a dictionary-row connection using the required DATABASE_URL setting."""
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)


def initialize() -> None:
    """Migrate the registry and mark previous live connections as unknown."""
    migrate("station")
    with connect() as conn:
        # A previous process cannot prove a socket is still connected after restart.
        conn.execute("""UPDATE stations SET connection_state = 'unknown',
                        connection_observed_at = now() WHERE connection_state = 'connected'""")
