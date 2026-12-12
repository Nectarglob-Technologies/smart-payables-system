"""Alembic environment. Migrations always connect as pay_owner (DB_OWNER_* in backend/.env)."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Autogenerate is deliberately off: the table classes don't mirror the whole schema yet,
# and autogenerate would then propose dropping tables. Write migrations by hand.
target_metadata = None

# alembic_version lives in "public" so its place never depends on whether "pay" exists yet.
VERSION_TABLE_SCHEMA = "public"


def run_migrations_offline() -> None:
    """Writes the SQL to the screen instead of running it (uv run alembic upgrade head --sql)."""
    url = get_settings().database_url(owner=True).render_as_string(hide_password=True)
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        version_table_schema=VERSION_TABLE_SCHEMA,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(get_settings().database_url(owner=True), poolclass=NullPool)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            version_table_schema=VERSION_TABLE_SCHEMA,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
