"""Transactional request identity for gateway-to-session retries.

The key identifies an internal request, not a charger action across reconnects.
The operation record and business changes must use the same database transaction.
"""

import hashlib
import json
from collections.abc import Callable
from typing import Any
from uuid import UUID

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel


def compact_response(
    conn: psycopg.Connection[dict[str, Any]], result: dict[str, Any]
) -> dict[str, Any]:
    """Keep session fields and a reading boundary instead of copying the history.

    Session readings are append-only in this slice. The session row is locked by
    the caller, so the maximum reading ID identifies exactly the original response.
    """
    snapshot: dict[str, Any] = dict(result)
    snapshot.pop("readings")
    latest: dict[str, Any] | None = conn.execute(
        query="SELECT MAX(id) AS reading_id FROM session_meter_readings WHERE session_id = %s",
        params=(result["id"],),
    ).fetchone()
    if latest is None:
        raise RuntimeError("could not determine reading boundary")
    return {"snapshot_version": 1, "session": snapshot, "reading_id": latest["reading_id"]}


def restore_response(
    conn: psycopg.Connection[dict[str, Any]], stored: dict[str, Any]
) -> dict[str, Any]:
    """Reconstruct a historical response; retain support for pre-existing full snapshots."""
    if "snapshot_version" not in stored:
        return stored
    if stored["snapshot_version"] != 1 or not isinstance(stored.get("session"), dict):
        raise RuntimeError("unsupported operation response snapshot")
    session: dict[str, Any] = dict(stored["session"])
    reading_id: object = stored.get("reading_id")
    if reading_id is not None and (not isinstance(reading_id, int) or isinstance(reading_id, bool)):
        raise RuntimeError("invalid operation reading boundary")
    readings: list[dict[str, Any]] = conn.execute(
        query="SELECT observed_at, received_at, energy_wh FROM session_meter_readings "
        "WHERE session_id = %s AND id <= %s ORDER BY id",
        params=(session["id"], reading_id),
    ).fetchall()
    session["readings"] = readings
    return session


def perform_once(
    conn: psycopg.Connection[dict[str, Any]],
    operation_id: UUID | None,
    operation: str,
    request: BaseModel,
    apply: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """Apply a mutation or replay its committed response for the same internal request.

    Concurrent inserts of the same ID serialize at the primary key. PostgreSQL rolls
    back the ledger row along with the mutation if the operation fails before commit.
    """
    if operation_id is None:
        return apply()
    canonical: str = json.dumps(
        {"operation": operation, "body": request.model_dump(mode="json")},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    request_hash: str = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    inserted: dict[str, Any] | None = conn.execute(
        query="INSERT INTO session_operations (operation_id, request_hash) VALUES (%s, %s) "
        "ON CONFLICT DO NOTHING RETURNING operation_id",
        params=(operation_id, request_hash),
    ).fetchone()
    if inserted is None:
        existing: dict[str, Any] | None = conn.execute(
            query="SELECT request_hash, response FROM session_operations WHERE operation_id = %s",
            params=(operation_id,),
        ).fetchone()
        if existing is None:
            raise RuntimeError("committed operation record missing")
        if existing["request_hash"] != request_hash:
            raise HTTPException(
                status_code=409, detail="operation ID reused with a different request"
            )
        response: object = existing["response"]
        if not isinstance(response, dict):
            raise RuntimeError("committed operation response missing")
        return restore_response(conn=conn, stored=dict(response))
    result: dict[str, Any] = apply()
    conn.execute(
        query="UPDATE session_operations SET response = %s WHERE operation_id = %s",
        params=(Jsonb(obj=compact_response(conn=conn, result=result)), operation_id),
    )
    return result
