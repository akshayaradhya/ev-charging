"""Publish one service-owned outbox using broker confirms and transaction locks."""

import json
import logging
import time
from typing import Any, Literal

import pika

from common.broker import QUEUE, connect_broker, declare_queue
from common.db import connect
from common.logging import configure_logging, log_event

OutboxOwner = Literal["session", "station"]
logger: logging.Logger = logging.getLogger("ev.outbox")


def publish_one(channel: Any, owner: OutboxOwner) -> bool:
    """Publish one locked row; leave it pending if confirmation or commit fails."""
    select_query: str = {
        "session": "SELECT event_id, payload FROM session_outbox WHERE published_at IS NULL "
        "ORDER BY created_at, event_id FOR UPDATE SKIP LOCKED LIMIT 1",
        "station": "SELECT event_id, payload FROM station_outbox WHERE published_at IS NULL "
        "ORDER BY created_at, event_id FOR UPDATE SKIP LOCKED LIMIT 1",
    }[owner]
    update_query: str = {
        "session": "UPDATE session_outbox SET published_at = now() WHERE event_id = %s",
        "station": "UPDATE station_outbox SET published_at = now() WHERE event_id = %s",
    }[owner]
    with connect() as conn:
        row: dict[str, Any] | None = conn.execute(query=select_query).fetchone()
        if row is None:
            return False
        try:
            channel.basic_publish(
                exchange="",
                routing_key=QUEUE,
                body=json.dumps(row["payload"]).encode(),
                properties=pika.BasicProperties(
                    delivery_mode=2,
                    content_type="application/json",
                    message_id=str(row["event_id"]),
                ),
                mandatory=True,
            )
        except Exception as exc:
            log_event(
                logger,
                logging.WARNING,
                "outbox.publish_failed",
                owner=owner,
                event_id=str(row["event_id"]),
                error_type=type(exc).__name__,
            )
            raise
        log_event(
            logger,
            logging.INFO,
            "outbox.broker_confirmed",
            owner=owner,
            event_id=str(row["event_id"]),
        )
        conn.execute(query=update_query, params=(row["event_id"],))
    return True


def run_publisher(owner: OutboxOwner) -> None:
    """Reconnect and retry one owner's pending events until stopped."""
    configure_logging()
    while True:
        try:
            connection: Any = connect_broker()
            try:
                channel: Any = connection.channel()
                declare_queue(channel=channel)
                channel.confirm_delivery()
                while True:
                    if not publish_one(channel=channel, owner=owner):
                        connection.process_data_events(time_limit=1)
            finally:
                if connection.is_open:
                    connection.close()
        except Exception as exc:
            log_event(
                logger,
                logging.WARNING,
                "outbox.retrying",
                owner=owner,
                error_type=type(exc).__name__,
            )
            time.sleep(2)
