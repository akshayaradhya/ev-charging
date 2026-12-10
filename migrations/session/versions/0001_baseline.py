"""Create the session authority's initial tables and uniqueness constraint.

Revision ID: session_base_v2
"""

from alembic import op

revision: str = "session_base_v2"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Create the session schema; fail if unversioned tables already exist."""
    op.execute("""CREATE TABLE charging_sessions (
        id UUID PRIMARY KEY, transaction_id SERIAL UNIQUE NOT NULL,
        station_id UUID NOT NULL, connector_id INTEGER NOT NULL CHECK (connector_id > 0),
        state TEXT NOT NULL CHECK (state IN ('active', 'completed')),
        started_at TIMESTAMPTZ NOT NULL,
        meter_start_wh BIGINT NOT NULL CHECK (meter_start_wh >= 0),
        stopped_at TIMESTAMPTZ, meter_stop_wh BIGINT,
        CHECK ((state = 'active' AND stopped_at IS NULL AND meter_stop_wh IS NULL) OR
               (state = 'completed' AND stopped_at IS NOT NULL AND meter_stop_wh IS NOT NULL))
    )""")
    op.execute("""CREATE UNIQUE INDEX one_active_session_per_connector
        ON charging_sessions (station_id, connector_id) WHERE state = 'active'""")
    op.execute("""CREATE TABLE session_meter_readings (
        id BIGSERIAL PRIMARY KEY, session_id UUID NOT NULL REFERENCES charging_sessions(id),
        observed_at TIMESTAMPTZ NOT NULL, received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        energy_wh BIGINT NOT NULL CHECK (energy_wh >= 0)
    )""")
    op.execute(
        "CREATE INDEX session_history_by_station ON charging_sessions "
        "(station_id, transaction_id DESC)"
    )
    op.execute("""CREATE TABLE session_operations (
        operation_id UUID PRIMARY KEY,
        request_hash CHAR(64) NOT NULL,
        response JSONB,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""")


def downgrade() -> None:
    """Disallow destructive schema rollback; use a tested backup restore instead."""
    raise NotImplementedError("restore a backup instead of downgrading sessions")
