"""Matching (A6): a person's choice of PO line for an invoice line, and an index.

When the automatic pairing is wrong, a clerk or the purchase team picks the PO line; matching
then uses that choice every time it runs again.

Revision ID: 0006_matching
Revises: 0005_validation
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006_matching"
down_revision: str | None = "0005_validation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE pay.invoice_line ADD COLUMN manual_po_line_id uuid "
        "REFERENCES pay.purchase_order_line(id) ON DELETE SET NULL"
    )
    # "How much of this PO line have our other invoices already claimed?"
    op.execute("CREATE INDEX ix_match_alloc_pol ON pay.match_allocation (purchase_order_line_id)")


def downgrade() -> None:
    op.execute("DROP INDEX pay.ix_match_alloc_pol")
    op.execute("ALTER TABLE pay.invoice_line DROP COLUMN manual_po_line_id")
