"""Persist internal request identities and committed responses for safe retries.

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision: str = "0003"
down_revision: str = "0002"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Create the transactional ledger for gateway-to-session operations."""
    op.execute("""CREATE TABLE session_operations (
        operation_id UUID PRIMARY KEY,
        request_hash CHAR(64) NOT NULL,
        response JSONB,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""")


def downgrade() -> None:
    """Refuse to discard replay protection without an explicit recovery plan."""
    raise NotImplementedError("operation replay history cannot be safely discarded")
