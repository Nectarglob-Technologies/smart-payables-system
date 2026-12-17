"""Validations, reason codes, owners and ageing (B3).

- location: BC locations with their GST state (connector 1.3), for the place-of-supply check
- vendor.no_po_needed: vendors that may bill without a PO (electricity, rent ...); set in our
  app, never overwritten by the BC sync
- invoice_exception: new types po_problem (Purchase) and invoice_date (Accounts)
- exception_assignment: who held an exception and from when (every hand-off), for ageing
  "time per team"; open exceptions get their current owner as the first row
- rule_set: new rule table resolution_reasons (the reason codes for closing an exception)

Existing data stays as it is; exceptions closed before B3 keep their codes and notes.

Revision ID: 0012_validations_reasons
Revises: 0011_matching_v2
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012_validations_reasons"
down_revision: str | None = "0011_matching_v2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TYPES = (
    "'gst', 'duplicate', 'bank_change', 'price_variance', 'quantity_variance', 'missing_po', "
    "'missing_receipt', 'vendor_unknown', 'low_confidence', 'itc_risk', 'msme_due', "
    "'posting_failed', 'other'"
)
RULE_KEYS = (
    "'approval_matrix', 'match_tolerance', 'exception_routing', 'tds_section', "
    "'duplicate_threshold', 'auto_approval'"
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE pay.location (
            id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            company_id           uuid NOT NULL REFERENCES pay.company(id),
            code                 text NOT NULL,
            name                 text,
            state_code           text,         -- BC's state code, e.g. MH
            gst_state_code       char(2),      -- e.g. 27 (from the GSTIN or the state)
            gst_registration_no  text,
            erp_modified_at      timestamptz,
            synced_at            timestamptz NOT NULL DEFAULT now(),
            UNIQUE (company_id, code)
        )
    """)
    op.execute("ALTER TABLE pay.vendor ADD COLUMN no_po_needed boolean NOT NULL DEFAULT false")
    op.execute(
        "ALTER TABLE pay.invoice_exception "
        "DROP CONSTRAINT IF EXISTS invoice_exception_exception_type_check"
    )
    op.execute(
        "ALTER TABLE pay.invoice_exception ADD CONSTRAINT invoice_exception_exception_type_check "
        f"CHECK (exception_type IN ({TYPES}, 'po_problem', 'invoice_date'))"
    )
    op.execute("""
        CREATE TABLE pay.exception_assignment (
            id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            exception_id      uuid NOT NULL REFERENCES pay.invoice_exception(id) ON DELETE CASCADE,
            assigned_role     text,
            assigned_user_id  uuid REFERENCES pay.app_user(id),
            from_at           timestamptz NOT NULL DEFAULT now(),
            assigned_by       uuid REFERENCES pay.app_user(id),
            note              text
        )
    """)
    op.execute(
        "CREATE INDEX ix_exception_assignment ON pay.exception_assignment (exception_id, from_at)"
    )
    op.execute("""
        INSERT INTO pay.exception_assignment (exception_id, assigned_role, assigned_user_id, from_at)
        SELECT id, assigned_role, assigned_user_id, created_at FROM pay.invoice_exception
    """)
    op.execute("ALTER TABLE pay.rule_set DROP CONSTRAINT IF EXISTS rule_set_rule_key_check")
    op.execute(
        "ALTER TABLE pay.rule_set ADD CONSTRAINT rule_set_rule_key_check "
        f"CHECK (rule_key IN ({RULE_KEYS}, 'resolution_reasons'))"
    )
    # grants: the default privileges in sql/03_grants.sql cover new tables


def downgrade() -> None:
    op.execute("DELETE FROM pay.rule_set WHERE rule_key = 'resolution_reasons'")
    op.execute("ALTER TABLE pay.rule_set DROP CONSTRAINT rule_set_rule_key_check")
    op.execute(
        f"ALTER TABLE pay.rule_set ADD CONSTRAINT rule_set_rule_key_check CHECK (rule_key IN ({RULE_KEYS}))"
    )
    op.execute("DROP TABLE pay.exception_assignment")
    op.execute(
        "ALTER TABLE pay.invoice_exception DROP CONSTRAINT invoice_exception_exception_type_check"
    )
    op.execute(
        "ALTER TABLE pay.invoice_exception ADD CONSTRAINT invoice_exception_exception_type_check "
        f"CHECK (exception_type IN ({TYPES}))"
    )
    op.execute("ALTER TABLE pay.vendor DROP COLUMN no_po_needed")
    op.execute("DROP TABLE pay.location")
