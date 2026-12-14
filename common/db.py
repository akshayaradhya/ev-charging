"""PostgreSQL connection setup shared by both services."""

import os
from typing import Any

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row


def connect() -> psycopg.Connection[dict[str, Any]]:
    """Open a dictionary-row connection using the required DATABASE_URL setting."""
    return psycopg.connect(conninfo=os.environ["DATABASE_URL"], row_factory=dict_row)


def readiness() -> dict[str, str]:
    """Check database access without treating dependency loss as process death."""
    try:
        with connect() as conn:
            conn.execute(query="SELECT 1")
    except psycopg.Error as exc:
        raise HTTPException(status_code=503, detail="database unavailable") from exc
    return {"status": "ready"}
