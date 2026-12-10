"""Create the station registry and connector observations.

Revision ID: station_base_v2
"""

from alembic import op

revision: str = "station_base_v2"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Create the initial registry; fail if unversioned tables already exist."""
    op.execute("""CREATE TABLE stations (
        id UUID PRIMARY KEY, identity VARCHAR(100) NOT NULL UNIQUE,
        boot_at TIMESTAMPTZ, connection_state TEXT NOT NULL DEFAULT 'unknown',
        connection_observed_at TIMESTAMPTZ
    )""")
    op.execute("""CREATE TABLE connectors (
        station_id UUID NOT NULL REFERENCES stations(id),
        connector_id INTEGER NOT NULL CHECK (connector_id > 0),
        status TEXT, error_code TEXT, device_timestamp TIMESTAMPTZ,
        received_at TIMESTAMPTZ,
        PRIMARY KEY (station_id, connector_id)
    )""")


def downgrade() -> None:
    """Disallow destructive schema rollback; use a tested backup restore instead."""
    raise NotImplementedError("restore a backup instead of downgrading the registry")
