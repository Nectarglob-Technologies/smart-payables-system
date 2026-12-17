"""Matching v2 and the resolution workbench (B2).

- item_unit_of_measure: each item's units from BC (MT = 1000 KG, BOX = 100 PCS), so an
  invoice billed in another unit than the PO is converted before matching
- invoice_line.charge_type: freight, packing, loading, insurance, customs, other (empty =
  goods or a service)
- manual_allocation: a person's choice of receipt line(s) and quantity for an invoice line
- charge_assignment: a charge (e.g. a transporter's freight) spread over receipt lines,
  possibly of another vendor; posted to BC as an item charge (B6)

Existing invoices keep their matches; the new tables start empty.

Revision ID: 0011_matching_v2
Revises: 0010_hardening
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011_matching_v2"
down_revision: str | None = "0010_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE pay.item_unit_of_measure (
            item_id          uuid NOT NULL REFERENCES pay.item(id) ON DELETE CASCADE,
            uom_code         text NOT NULL,
            qty_per_base     numeric(18,6) NOT NULL CHECK (qty_per_base > 0),
            erp_modified_at  timestamptz,
            synced_at        timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (item_id, uom_code)
        )
    """)
    op.execute(
        "ALTER TABLE pay.invoice_line ADD COLUMN charge_type text CHECK (charge_type IN "
        "('freight', 'packing', 'loading', 'insurance', 'customs', 'other'))"
    )
    op.execute("""
        CREATE TABLE pay.manual_allocation (
            id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            invoice_line_id        uuid NOT NULL REFERENCES pay.invoice_line(id) ON DELETE CASCADE,
            goods_receipt_line_id  uuid NOT NULL REFERENCES pay.goods_receipt_line(id),
            qty                    pay.quantity NOT NULL CHECK (qty > 0),
            created_by             uuid REFERENCES pay.app_user(id),
            created_at             timestamptz NOT NULL DEFAULT now(),
            UNIQUE (invoice_line_id, goods_receipt_line_id)
        )
    """)
    op.execute("""
        CREATE TABLE pay.charge_assignment (
            id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            invoice_line_id        uuid NOT NULL REFERENCES pay.invoice_line(id) ON DELETE CASCADE,
            goods_receipt_line_id  uuid NOT NULL REFERENCES pay.goods_receipt_line(id),
            amount                 pay.money NOT NULL,
            basis                  text NOT NULL CHECK (basis IN ('value', 'quantity')),
            treatment              text NOT NULL DEFAULT 'item_charge'
                                   CHECK (treatment IN ('item_charge', 'gl_account')),
            created_by             uuid REFERENCES pay.app_user(id),
            created_at             timestamptz NOT NULL DEFAULT now(),
            UNIQUE (invoice_line_id, goods_receipt_line_id)
        )
    """)
    op.execute(
        "CREATE INDEX ix_charge_assignment_receipt ON pay.charge_assignment (goods_receipt_line_id)"
    )
    # grants: the default privileges in sql/03_grants.sql cover new tables


def downgrade() -> None:
    op.execute("DROP TABLE pay.charge_assignment")
    op.execute("DROP TABLE pay.manual_allocation")
    op.execute("ALTER TABLE pay.invoice_line DROP COLUMN charge_type")
    op.execute("DROP TABLE pay.item_unit_of_measure")
