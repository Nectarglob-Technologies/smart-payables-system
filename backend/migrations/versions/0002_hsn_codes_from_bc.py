"""HSN/SAC codes on items and PO lines come from BC: no longer tied to the reference table.

The baseline required item.hsn_sac_code and purchase_order_line.hsn_sac_code to exist in
pay.hsn_sac. That table holds GST rates and is loaded separately, so the BC sync would fail
for any code not loaded yet. The codes are now plain values; the GST checks (A4) compare
them with pay.hsn_sac and report unknown codes instead.

Revision ID: 0002_hsn_codes_from_bc
Revises: 0001_baseline
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_hsn_codes_from_bc"
down_revision: str | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE pay.item DROP CONSTRAINT IF EXISTS item_hsn_sac_code_fkey")
    op.execute(
        "ALTER TABLE pay.purchase_order_line "
        "DROP CONSTRAINT IF EXISTS purchase_order_line_hsn_sac_code_fkey"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE pay.item ADD CONSTRAINT item_hsn_sac_code_fkey "
        "FOREIGN KEY (hsn_sac_code) REFERENCES pay.hsn_sac(code)"
    )
    op.execute(
        "ALTER TABLE pay.purchase_order_line ADD CONSTRAINT purchase_order_line_hsn_sac_code_fkey "
        "FOREIGN KEY (hsn_sac_code) REFERENCES pay.hsn_sac(code)"
    )
