"""Add a durable handoff for session lifecycle events."""

from alembic import op

revision: str = "session_activity_outbox"
down_revision: str | None = "session_base_v2"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Create the session-owned event outbox."""
    op.execute("""CREATE TABLE session_outbox (
        event_id UUID PRIMARY KEY, payload JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(), published_at TIMESTAMPTZ
    )""")
    op.execute(
        "CREATE INDEX session_outbox_pending ON session_outbox (created_at, event_id) "
        "WHERE published_at IS NULL"
    )


def downgrade() -> None:
    """Disallow destructive rollback."""
    raise NotImplementedError("restore a backup instead")
