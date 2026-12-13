"""Consume session lifecycle events into an idempotent activity history."""

import logging
import time
from typing import Any

from activity_service.repository import record_activity
from common.broker import QUEUE, connect_broker, declare_queue
from common.events import EVENT_ADAPTER, ActivityEvent, SessionEvent
from common.logging import configure_logging, log_event
from migrations.runner import migrate

logger: logging.Logger = logging.getLogger("ev.activity-consumer")


def consume(channel: Any, method: Any, properties: Any, body: bytes) -> None:
    """Acknowledge only after the activity transaction commits."""
    event: ActivityEvent = EVENT_ADAPTER.validate_json(body)
    try:
        record_activity(event=event)
    except Exception as exc:
        log_event(
            logger,
            logging.WARNING,
            "activity.persist_failed",
            event_id=str(event.event_id),
            error_type=type(exc).__name__,
        )
        raise
    log_event(
        logger,
        logging.INFO,
        "activity.persisted",
        event_id=str(event.event_id),
        event_type=event.event_type,
        station_id=str(event.station_id),
        session_id=str(event.session_id) if isinstance(event, SessionEvent) else None,
        operation_id=str(event.operation_id)
        if isinstance(event, SessionEvent) and event.operation_id
        else None,
    )
    channel.basic_ack(delivery_tag=method.delivery_tag)


def main() -> None:
    """Reconnect after failures; invalid messages remain unacknowledged for inspection."""
    configure_logging()
    migrate(service="activity")
    while True:
        try:
            connection: Any = connect_broker()
            try:
                channel: Any = connection.channel()
                declare_queue(channel=channel)
                channel.basic_qos(prefetch_count=1)
                channel.basic_consume(queue=QUEUE, on_message_callback=consume, auto_ack=False)
                channel.start_consuming()
            finally:
                if connection.is_open:
                    connection.close()
        except Exception as exc:
            log_event(logger, logging.WARNING, "activity.retrying", error_type=type(exc).__name__)
            time.sleep(2)


if __name__ == "__main__":
    main()
