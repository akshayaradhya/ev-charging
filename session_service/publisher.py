"""Publish committed session outbox events with broker confirms and retries."""

from typing import Any

from common.outbox import publish_one as publish_outbox
from common.outbox import run_publisher


def publish_one(channel: Any) -> bool:
    """Publish one session-owned event."""
    return publish_outbox(channel=channel, owner="session")


def main() -> None:
    """Run the session outbox publisher."""
    run_publisher(owner="session")


if __name__ == "__main__":
    main()
