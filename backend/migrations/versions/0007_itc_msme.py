"""ITC reconciliation and MSME (A8).

- vendor: MSME activity (a trader isn't covered by the MSME payment rule) and whether there is
  a written payment agreement (45 days at most) or not (15 days)
- itc_reconciliation: the IMS action we suggest, and the tax team's decision on each result

Revision ID: 0007_itc_msme
Revises: 0006_matching
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007_itc_msme"
down_revision: str | None = "0006_matching"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE pay.vendor "
        "ADD COLUMN msme_activity text CHECK (msme_activity IN ('manufacturing', 'services', 'trading')), "
        "ADD COLUMN msme_written_agreement boolean NOT NULL DEFAULT false"
    )
    op.execute(
        "ALTER TABLE pay.itc_reconciliation "
        "ADD COLUMN ims_suggestion text CHECK (ims_suggestion IN ('accept', 'reject', 'pending')), "
        "ADD COLUMN decision text CHECK (decision IN "
        "('follow_up', 'accept_2b', 'not_eligible', 'linked', 'reject_in_ims', 'hold_payment')), "
        "ADD COLUMN decision_note text, "
        "ADD COLUMN decided_by uuid REFERENCES pay.app_user(id), "
        "ADD COLUMN decided_at timestamptz"
    )
    op.execute(
        "CREATE INDEX ix_itc_recon_entry ON pay.itc_reconciliation (gstr2b_entry_id) WHERE is_current"
    )


def downgrade() -> None:
    op.execute("DROP INDEX pay.ix_itc_recon_entry")
    op.execute(
        "ALTER TABLE pay.itc_reconciliation DROP COLUMN decided_at, DROP COLUMN decided_by, "
        "DROP COLUMN decision_note, DROP COLUMN decision, DROP COLUMN ims_suggestion"
    )
    op.execute(
        "ALTER TABLE pay.vendor DROP COLUMN msme_written_agreement, DROP COLUMN msme_activity"
    )
