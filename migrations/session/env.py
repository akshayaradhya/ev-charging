"""Configure session migrations using the runner's transaction and connection."""

from alembic import context
from sqlalchemy.engine import Connection

connection: Connection = context.config.attributes["connection"]
context.configure(connection=connection, version_table="alembic_session_version")
with context.begin_transaction():
    context.run_migrations()
