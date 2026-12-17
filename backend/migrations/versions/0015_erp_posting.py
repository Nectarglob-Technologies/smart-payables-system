"""Real posting into BC (B6a): invoice status 'in_erp' and BC's GST on the posted invoice.

- invoice.status 'in_erp': created in BC as a purchase invoice (ERP_POST_MODE=create), waiting
  for an accountant to post it there; the BC sync sees it posted and finishes it
- invoice.erp_gst_amount: the GST BC calculated when it posted the invoice (compared with the
  invoice's own GST)

Revision ID: 0015_erp_posting
Revises: 0014_dimensions_learning
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0015_erp_posting"
down_revision: str | None = "0014_dimensions_learning"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = (
    "'draft', 'validating', 'needs_review', 'exception', 'pending_approval', 'approved', "
    "'posting', 'posted', 'rejected', 'duplicate', 'cancelled'"
)


def upgrade() -> None:
    op.execute("ALTER TABLE pay.invoice DROP CONSTRAINT IF EXISTS invoice_status_check")
    op.execute(
        "ALTER TABLE pay.invoice ADD CONSTRAINT invoice_status_check "
        f"CHECK (status IN ({STATUSES}, 'in_erp'))"
    )
    op.execute("ALTER TABLE pay.invoice ADD COLUMN erp_gst_amount pay.money")


def downgrade() -> None:
    op.execute("UPDATE pay.invoice SET status = 'posting' WHERE status = 'in_erp'")
    op.execute("ALTER TABLE pay.invoice DROP COLUMN erp_gst_amount")
    op.execute("ALTER TABLE pay.invoice DROP CONSTRAINT invoice_status_check")
    op.execute(
        f"ALTER TABLE pay.invoice ADD CONSTRAINT invoice_status_check CHECK (status IN ({STATUSES}))"
    )
