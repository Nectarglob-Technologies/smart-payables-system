"""Division / Location on invoice lines, and per-vendor learning (B4b).

- invoice_line_dimension: where each invoice line's cost goes in BC (location and the two
  global dimensions; dimension 1 = Division), one row per part when a line is split over
  receipts at different locations; worked out after every match (manual rows are kept)
- vendor.default_location_code / default_dimension_1_code / default_dimension_2_code: for
  lines without a PO (set in our app; the BC sync never changes them)
- vendor_lesson: corrections people made on a vendor's invoices; applied by themselves after 3
- extracted_field.source: new value 'learned'

Existing data stays as it is; invoices get their dimensions when they're next matched.

Revision ID: 0014_dimensions_learning
Revises: 0013_vendor_types
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0014_dimensions_learning"
down_revision: str | None = "0013_vendor_types"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE pay.invoice_line_dimension (
            id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            invoice_line_id   uuid NOT NULL REFERENCES pay.invoice_line(id) ON DELETE CASCADE,
            location_code     text,
            dimension_1_code  text,
            dimension_2_code  text,
            qty               pay.quantity,
            amount            pay.money NOT NULL,
            source            text NOT NULL
                              CHECK (source IN ('receipt', 'po', 'charge', 'vendor', 'manual')),
            created_by        uuid REFERENCES pay.app_user(id),
            created_at        timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute(
        "CREATE INDEX ix_invoice_line_dimension ON pay.invoice_line_dimension (invoice_line_id)"
    )
    op.execute(
        "ALTER TABLE pay.vendor ADD COLUMN default_location_code text, "
        "ADD COLUMN default_dimension_1_code text, ADD COLUMN default_dimension_2_code text"
    )
    op.execute("""
        CREATE TABLE pay.vendor_lesson (
            id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            vendor_id        uuid NOT NULL REFERENCES pay.vendor(id) ON DELETE CASCADE,
            scope            text NOT NULL CHECK (scope IN ('header', 'line')),
            field_name       text NOT NULL,
            from_value       text NOT NULL DEFAULT '',   -- as read ('' = not found)
            to_value         text NOT NULL,              -- what people changed it to
            times_seen       integer NOT NULL DEFAULT 1, -- on this many invoices
            times_applied    integer NOT NULL DEFAULT 0,
            is_active        boolean NOT NULL DEFAULT true,
            last_invoice_id  uuid,
            last_seen_at     timestamptz NOT NULL DEFAULT now(),
            created_at       timestamptz NOT NULL DEFAULT now(),
            UNIQUE (vendor_id, scope, field_name, from_value, to_value)
        )
    """)
    op.execute(
        "ALTER TABLE pay.extracted_field DROP CONSTRAINT IF EXISTS extracted_field_source_check"
    )
    op.execute(
        "ALTER TABLE pay.extracted_field ADD CONSTRAINT extracted_field_source_check "
        "CHECK (source IN ('page', 'qr', 'microsoft', 'calculated', 'learned'))"
    )
    # grants: the default privileges in sql/03_grants.sql cover the new tables


def downgrade() -> None:
    op.execute("UPDATE pay.extracted_field SET source = NULL WHERE source = 'learned'")
    op.execute("ALTER TABLE pay.extracted_field DROP CONSTRAINT extracted_field_source_check")
    op.execute(
        "ALTER TABLE pay.extracted_field ADD CONSTRAINT extracted_field_source_check "
        "CHECK (source IN ('page', 'qr', 'microsoft', 'calculated'))"
    )
    op.execute("DROP TABLE pay.vendor_lesson")
    op.execute(
        "ALTER TABLE pay.vendor DROP COLUMN default_location_code, "
        "DROP COLUMN default_dimension_1_code, DROP COLUMN default_dimension_2_code"
    )
    op.execute("DROP TABLE pay.invoice_line_dimension")
