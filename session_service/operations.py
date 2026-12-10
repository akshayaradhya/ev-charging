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
        "INSERT INTO session_operations (operation_id, request_hash) VALUES (%s, %s) "
        "ON CONFLICT DO NOTHING RETURNING operation_id",
        (operation_id, request_hash),
    ).fetchone()
    if inserted is None:
        existing: dict[str, Any] | None = conn.execute(
            "SELECT request_hash, response FROM session_operations WHERE operation_id = %s",
            (operation_id,),
        ).fetchone()
        if existing is None:
            raise RuntimeError("committed operation record missing")
        if existing["request_hash"] != request_hash:
            raise HTTPException(409, "operation ID reused with a different request")
        response: object = existing["response"]
        if not isinstance(response, dict):
            raise RuntimeError("committed operation response missing")
        return dict(response)
    result: dict[str, Any] = apply()
    conn.execute(
        "UPDATE session_operations SET response = %s WHERE operation_id = %s",
        (Jsonb(result), operation_id),
    )
    return result
