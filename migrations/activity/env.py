"""Configure the activity service migration history."""

from alembic import context
from sqlalchemy.engine import Connection

connection: Connection = context.config.attributes["connection"]
context.configure(connection=connection, version_table="alembic_activity_version")
with context.begin_transaction():
    context.run_migrations()
