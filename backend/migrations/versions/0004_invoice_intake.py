"""Invoice intake: an invoice may be incomplete while it's being reviewed.

A badly scanned invoice can come out of extraction without a number, a date or a total.
It must still be saved, so a person can type the missing values in. These become required
when the invoice is submitted (status beyond 'needs_review'); a CHECK enforces that.

Revision ID: 0004_invoice_intake
Revises: 0003_job_queue
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004_invoice_intake"
down_revision: str | None = "0003_job_queue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EDITABLE = "('draft', 'needs_review', 'rejected', 'duplicate', 'cancelled')"


def upgrade() -> None:
    op.execute("ALTER TABLE pay.invoice ALTER COLUMN invoice_no DROP NOT NULL")
    op.execute("ALTER TABLE pay.invoice ALTER COLUMN invoice_date DROP NOT NULL")
    op.execute("ALTER TABLE pay.invoice ALTER COLUMN grand_total SET DEFAULT 0")
    op.execute(
        "ALTER TABLE pay.invoice ADD CONSTRAINT ck_invoice_complete_after_review CHECK ("
        f"status IN {EDITABLE} OR (invoice_no IS NOT NULL AND invoice_date IS NOT NULL))"
    )
    # The inbox lists documents of one company, newest first.
    op.execute("CREATE INDEX ix_document_company ON pay.document (company_id, received_at DESC)")
    op.execute("CREATE INDEX ix_invoice_document ON pay.invoice (document_id)")
    op.execute(
        "CREATE INDEX ix_extraction_run_document ON pay.extraction_run (document_id, started_at DESC)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX pay.ix_extraction_run_document")
    op.execute("DROP INDEX pay.ix_invoice_document")
    op.execute("DROP INDEX pay.ix_document_company")
    op.execute("ALTER TABLE pay.invoice DROP CONSTRAINT ck_invoice_complete_after_review")
    op.execute("ALTER TABLE pay.invoice ALTER COLUMN grand_total DROP DEFAULT")
    op.execute("ALTER TABLE pay.invoice ALTER COLUMN invoice_date SET NOT NULL")
    op.execute("ALTER TABLE pay.invoice ALTER COLUMN invoice_no SET NOT NULL")
