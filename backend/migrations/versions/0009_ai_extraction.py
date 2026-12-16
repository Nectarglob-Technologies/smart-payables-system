"""Real invoice reading (B1): where each value came from, QR signature, vendor match.

- extracted_field: source (page, qr, microsoft, calculated; empty = read by the extractor)
  and a note for the reviewer ("Printed X, but the e-invoice QR says Y")
- extraction_run: notes about the reading ("only pages 1-10 read")
- vendor: e-invoice applicable (from BC, connector 1.1): an invoice without IRN is flagged
- invoice: how the vendor was recognised (gstin, pan, name, manual)

Existing rows keep working: all new columns are empty or false.

Revision ID: 0009_ai_extraction
Revises: 0008_bc_realtime
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009_ai_extraction"
down_revision: str | None = "0008_bc_realtime"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE pay.extracted_field "
        "ADD COLUMN source text CHECK (source IN ('page', 'qr', 'microsoft', 'calculated')), "
        "ADD COLUMN note text"
    )
    op.execute(
        "ALTER TABLE pay.extraction_run ADD COLUMN notes jsonb NOT NULL DEFAULT '[]'::jsonb"
    )
    op.execute(
        "ALTER TABLE pay.vendor ADD COLUMN e_invoice_applicable boolean NOT NULL DEFAULT false"
    )
    op.execute(
        "ALTER TABLE pay.invoice ADD COLUMN vendor_match text "
        "CHECK (vendor_match IN ('gstin', 'pan', 'name', 'manual'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE pay.invoice DROP COLUMN vendor_match")
    op.execute("ALTER TABLE pay.vendor DROP COLUMN e_invoice_applicable")
    op.execute("ALTER TABLE pay.extraction_run DROP COLUMN notes")
    op.execute("ALTER TABLE pay.extracted_field DROP COLUMN note, DROP COLUMN source")
