"""Publish committed station observations to the activity queue."""

from common.outbox import run_publisher


def main() -> None:
    """Run the station-owned outbox publisher."""
    run_publisher(owner="station")


if __name__ == "__main__":
    main()
