"""Small structured logging convention for application-owned events."""

import json
import logging
from datetime import UTC, datetime
from typing import Any


class EventFormatter(logging.Formatter):
    """Render application events as one JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        """Include only explicitly supplied event fields."""
        fields: dict[str, Any] = getattr(record, "event_fields", {})
        return json.dumps(
            {
                "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
                "level": record.levelname,
                "service": record.name.removeprefix("ev."),
                "event": record.getMessage(),
                **fields,
            }
        )


def configure_logging() -> None:
    """Install one application handler and suppress verbose protocol traffic."""
    root: logging.Logger = logging.getLogger("ev")
    if not any(isinstance(handler.formatter, EventFormatter) for handler in root.handlers):
        handler: logging.StreamHandler[Any] = logging.StreamHandler()
        handler.setFormatter(EventFormatter())
        root.addHandler(handler)
    root.setLevel(logging.INFO)
    root.propagate = False
    # These libraries otherwise log protocol payloads, URLs or WebSocket paths at INFO.
    for name in ("ocpp", "httpx", "pika", "uvicorn.access", "uvicorn.error"):
        logging.getLogger(name).setLevel(logging.WARNING)


def log_event(logger: logging.Logger, level: int, event: str, **fields: str | int | None) -> None:
    """Emit a named event with explicitly selected, JSON-safe context."""
    logger.log(level, event, extra={"event_fields": fields})
