"""Baseline: the schema from sql/02_schema.sql, sql/03_grants.sql and sql/04_reference_data.sql.

On a database where the scripts were already run by hand (your laptop), this migration
only records the starting point. On an empty database (CI, Azure) it runs the three scripts.
sql/01_create_database_and_roles.sql is never run here: it needs the server admin.

Revision ID: 0001_baseline
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations.sql_loader import SQL_DIR, load_sql_script

revision: str = "0001_baseline"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCRIPTS = ("02_schema.sql", "03_grants.sql", "04_reference_data.sql")


def upgrade() -> None:
    bind = op.get_bind()
    schema_exists = bind.execute(sa.text("select to_regclass('pay.tenant') is not null")).scalar()
    if schema_exists:
        print("Schema 'pay' already exists (made by the sql scripts): recording the baseline only.")
        return
    # Run each script through the driver directly: the scripts contain DO blocks and '%'
    # format strings that SQLAlchemy's text() and parameter handling would misread.
    raw = bind.connection.driver_connection
    for name in SCRIPTS:
        raw.execute(load_sql_script(SQL_DIR / name))


def downgrade() -> None:
    raise RuntimeError("The baseline can't be downgraded. Drop the database and start again.")
