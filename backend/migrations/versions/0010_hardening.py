"""Hardening (A9): BC's local currency on the ERP connection.

- erp_connection.local_currency: BC's LCY Code (General Ledger Setup), read on every sync.
  Order amounts with a blank currency in BC are in this currency; the quality report warns
  when it isn't INR. Empty until the next sync (then assumed INR, as before).

Revision ID: 0010_hardening
Revises: 0009_ai_extraction
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010_hardening"
down_revision: str | None = "0009_ai_extraction"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE pay.erp_connection ADD COLUMN local_currency text")


def downgrade() -> None:
    op.execute("ALTER TABLE pay.erp_connection DROP COLUMN local_currency")
