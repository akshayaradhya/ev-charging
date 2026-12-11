"""PostgreSQL connection setup shared by both services."""

import os
from typing import Any

import psycopg
from psycopg.rows import dict_row


def connect() -> psycopg.Connection[dict[str, Any]]:
    """Open a dictionary-row connection using the required DATABASE_URL setting."""
    return psycopg.connect(conninfo=os.environ["DATABASE_URL"], row_factory=dict_row)
