"""Consume session lifecycle events into an idempotent activity history."""

import logging
import time
from typing import Any

from activity_service.repository import record_activity
from common.broker import QUEUE, connect_broker, declare_queue
from common.events import EVENT_ADAPTER, ActivityEvent
from migrations.runner import migrate

logger: logging.Logger = logging.getLogger(__name__)


def consume(channel: Any, method: Any, properties: Any, body: bytes) -> None:
    """Acknowledge only after the activity transaction commits."""
    event: ActivityEvent = EVENT_ADAPTER.validate_json(body)
    record_activity(event=event)
    channel.basic_ack(delivery_tag=method.delivery_tag)


def main() -> None:
    """Reconnect after failures; invalid messages remain unacknowledged for inspection."""
    logging.basicConfig(level=logging.INFO)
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
        except Exception:
            logger.exception("Activity consumer failed; retrying")
            time.sleep(2)


if __name__ == "__main__":
    main()
