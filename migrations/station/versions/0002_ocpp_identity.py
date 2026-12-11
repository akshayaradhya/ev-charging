"""Clarify that the charger-provided station identity belongs to OCPP.

Revision ID: station_ocpp_id
Revises: station_base_v2
"""

from alembic import op

revision: str = "station_ocpp_id"
down_revision: str = "station_base_v2"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Rename the column while preserving registered charger identities."""
    op.execute("ALTER TABLE stations RENAME COLUMN identity TO ocpp_identity")


def downgrade() -> None:
    """Restore the previous column name without changing its values."""
    op.execute("ALTER TABLE stations RENAME COLUMN ocpp_identity TO identity")
