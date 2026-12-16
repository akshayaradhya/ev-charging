"""RabbitMQ connection and durable activity queue configuration for the local demo."""

import os
from typing import Any

import pika

QUEUE: str = "session_activity_v1"
QUARANTINE_QUEUE: str = "session_activity_invalid_v1"


def connect_broker() -> Any:
    """Open a bounded blocking connection to the configured broker."""
    parameters: Any = pika.URLParameters(
        os.environ.get("AMQP_URL", "amqp://charging:local-only@rabbitmq:5672/%2F")
    )
    parameters.socket_timeout = 5
    parameters.blocked_connection_timeout = 5
    return pika.BlockingConnection(parameters)


def declare_queue(channel: Any) -> None:
    """Declare the persistent activity destination before publishing or consuming."""
    channel.queue_declare(queue=QUEUE, durable=True)
