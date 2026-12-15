"""Preserve session authorization decisions in the activity projection."""

from alembic import op

revision: str = "activity_authorization"
down_revision: str = "activity_station_events"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Add a nullable decision for new events while retaining historical rows."""
    op.execute(
        "ALTER TABLE session_activity ADD COLUMN authorization_status TEXT CHECK "
        "(authorization_status IN ('accepted', 'invalid', 'not_checked'))"
    )


def downgrade() -> None:
    """Disallow destructive rollback."""
    raise NotImplementedError("restore a backup instead")
