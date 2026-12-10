"""Index station session history in the order used by the operator API.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision: str = "0002"
down_revision: str = "0001"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Add an index for the bounded station history query."""
    op.execute(
        "CREATE INDEX session_history_by_station ON charging_sessions "
        "(station_id, transaction_id DESC)"
    )


def downgrade() -> None:
    """Drop the history index without changing session data."""
    op.execute("DROP INDEX session_history_by_station")
