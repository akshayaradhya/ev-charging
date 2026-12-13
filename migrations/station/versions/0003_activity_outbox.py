"""Add a station-owned outbox for committed gateway observations."""

from alembic import op

revision: str = "station_activity_outbox"
down_revision: str = "station_ocpp_id"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Create a durable handoff without changing existing station data."""
    op.execute("""CREATE TABLE station_outbox (
        event_id UUID PRIMARY KEY, payload JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(), published_at TIMESTAMPTZ
    )""")
    op.execute(
        "CREATE INDEX station_outbox_pending ON station_outbox (created_at, event_id) "
        "WHERE published_at IS NULL"
    )


def downgrade() -> None:
    """Disallow destructive rollback."""
    raise NotImplementedError("restore a backup instead")
