"""Store simulated charging credentials owned by the session service."""

from alembic import op

revision: str = "session_charging_tags"
down_revision: str | None = "session_activity_outbox"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Create an initially empty allowlist."""
    op.execute(
        "CREATE TABLE charging_tags (id_tag VARCHAR(20) PRIMARY KEY, active BOOLEAN NOT NULL, "
        "version INTEGER NOT NULL CHECK (version > 0))"
    )
    op.execute("CREATE UNIQUE INDEX charging_tags_casefolded ON charging_tags (lower(id_tag))")
    op.execute(
        "ALTER TABLE charging_sessions ADD COLUMN authorization_status TEXT NOT NULL "
        "DEFAULT 'not_checked' CHECK (authorization_status IN "
        "('accepted', 'invalid', 'not_checked'))"
    )


def downgrade() -> None:
    """Disallow destructive rollback."""
    raise NotImplementedError("restore a backup instead")
