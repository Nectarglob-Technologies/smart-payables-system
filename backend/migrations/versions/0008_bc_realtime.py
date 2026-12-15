"""Real BC data (B0): dimensions on order and receipt lines, webhook status.

- purchase_order_line / goods_receipt_line: BC location code and the two global dimensions
  (e.g. Division and Department), copied from BC for the client's Division/Location rules
- erp_connection: when BC last pushed a change notification (webhooks) and the subscriptions

Revision ID: 0008_bc_realtime
Revises: 0007_itc_msme
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008_bc_realtime"
down_revision: str | None = "0007_itc_msme"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("purchase_order_line", "goods_receipt_line"):
        op.execute(
            f"ALTER TABLE pay.{table} "
            "ADD COLUMN location_code text, "
            "ADD COLUMN dimension_1_code text, "
            "ADD COLUMN dimension_2_code text"
        )
    op.execute(
        "ALTER TABLE pay.erp_connection "
        "ADD COLUMN last_webhook_at timestamptz, "
        "ADD COLUMN webhook_subscriptions jsonb NOT NULL DEFAULT '[]'::jsonb, "
        "ADD COLUMN webhook_checked_at timestamptz"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE pay.erp_connection DROP COLUMN webhook_checked_at, "
        "DROP COLUMN webhook_subscriptions, DROP COLUMN last_webhook_at"
    )
    for table in ("purchase_order_line", "goods_receipt_line"):
        op.execute(
            f"ALTER TABLE pay.{table} DROP COLUMN dimension_2_code, "
            "DROP COLUMN dimension_1_code, DROP COLUMN location_code"
        )
