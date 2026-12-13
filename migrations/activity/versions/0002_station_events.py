"""Extend activity storage to include gateway observations."""

from alembic import op

revision: str = "activity_station_events"
down_revision: str = "activity_base"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Keep existing session events while adding nullable station event fields."""
    op.execute("ALTER TABLE session_activity ALTER COLUMN session_id DROP NOT NULL")
    op.execute("ALTER TABLE session_activity ALTER COLUMN transaction_id DROP NOT NULL")
    op.execute("ALTER TABLE session_activity ALTER COLUMN connector_id DROP NOT NULL")
    op.execute(
        "ALTER TABLE session_activity ADD COLUMN source TEXT NOT NULL DEFAULT 'session-service'"
    )
    op.execute("ALTER TABLE session_activity ALTER COLUMN source DROP DEFAULT")
    op.execute("ALTER TABLE session_activity ADD COLUMN status TEXT")
    op.execute("ALTER TABLE session_activity ADD COLUMN error_code TEXT")
    op.execute("ALTER TABLE session_activity ADD COLUMN device_timestamp TIMESTAMPTZ")


def downgrade() -> None:
    """Disallow destructive rollback."""
    raise NotImplementedError("restore a backup instead")
