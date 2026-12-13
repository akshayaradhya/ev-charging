"""Create the activity service's independent event history."""

from alembic import op

revision: str = "activity_base"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Store each processed event and its operator-visible fields together."""
    op.execute("""CREATE TABLE session_activity (
        event_id UUID PRIMARY KEY, event_type TEXT NOT NULL, session_id UUID NOT NULL,
        transaction_id INTEGER NOT NULL, station_id UUID NOT NULL, connector_id INTEGER NOT NULL,
        occurred_at TIMESTAMPTZ NOT NULL, recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        energy_wh BIGINT
    )""")
    op.execute(
        "CREATE INDEX activity_station_history ON session_activity "
        "(station_id, recorded_at DESC, event_id)"
    )


def downgrade() -> None:
    """Disallow destructive rollback."""
    raise NotImplementedError("restore a backup instead")
