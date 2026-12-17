"""Vendor types: import, unregistered, composition, exempted, SEZ; reverse charge;
Bill of Entry; handwritten invoices (B4a).

- vendor.gst_vendor_type: from BC's "GST Vendor Type" (blank in BC = registered)
- invoice.is_handwritten: read from a handwritten bill (every value checked by a person)
- invoice.rcm_tax_amount: GST we pay ourselves under reverse charge (invoice.reverse_charge
  already exists)
- bill_of_entry: the customs document for imported goods; the IGST paid on it is the GST
  credit (not the supplier's invoice)
- rule_set: new rule table reverse_charge_services (which SAC codes are under reverse charge)

Existing data stays as it is: vendors become 'registered' until the next sync.

Revision ID: 0013_vendor_types
Revises: 0012_validations_reasons
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013_vendor_types"
down_revision: str | None = "0012_validations_reasons"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RULE_KEYS = (
    "'approval_matrix', 'match_tolerance', 'exception_routing', 'tds_section', "
    "'duplicate_threshold', 'auto_approval', 'resolution_reasons'"
)


def upgrade() -> None:
    op.execute(
        "ALTER TABLE pay.vendor ADD COLUMN gst_vendor_type text NOT NULL DEFAULT 'registered' "
        "CHECK (gst_vendor_type IN ('registered', 'composite', 'unregistered', 'import', "
        "'exempted', 'sez'))"
    )
    op.execute("ALTER TABLE pay.invoice ADD COLUMN is_handwritten boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE pay.invoice ADD COLUMN rcm_tax_amount pay.money NOT NULL DEFAULT 0")
    op.execute("""
        CREATE TABLE pay.bill_of_entry (
            id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            company_id          uuid NOT NULL REFERENCES pay.company(id),
            invoice_id          uuid NOT NULL UNIQUE REFERENCES pay.invoice(id) ON DELETE CASCADE,
            boe_no              text NOT NULL,
            boe_date            date NOT NULL,
            port_code           text,
            assessable_value    pay.money NOT NULL DEFAULT 0,  -- in rupees, for customs
            basic_customs_duty  pay.money NOT NULL DEFAULT 0,
            social_welfare_surcharge pay.money NOT NULL DEFAULT 0,
            igst_paid           pay.money NOT NULL DEFAULT 0,  -- the GST credit
            created_by          uuid REFERENCES pay.app_user(id),
            created_at          timestamptz NOT NULL DEFAULT now(),
            updated_at          timestamptz NOT NULL DEFAULT now(),
            UNIQUE (company_id, boe_no, boe_date)
        )
    """)
    op.execute("ALTER TABLE pay.rule_set DROP CONSTRAINT IF EXISTS rule_set_rule_key_check")
    op.execute(
        "ALTER TABLE pay.rule_set ADD CONSTRAINT rule_set_rule_key_check "
        f"CHECK (rule_key IN ({RULE_KEYS}, 'reverse_charge_services'))"
    )
    # grants: the default privileges in sql/03_grants.sql cover the new table


def downgrade() -> None:
    op.execute("DELETE FROM pay.rule_set WHERE rule_key = 'reverse_charge_services'")
    op.execute("ALTER TABLE pay.rule_set DROP CONSTRAINT rule_set_rule_key_check")
    op.execute(
        f"ALTER TABLE pay.rule_set ADD CONSTRAINT rule_set_rule_key_check CHECK (rule_key IN ({RULE_KEYS}))"
    )
    op.execute("DROP TABLE pay.bill_of_entry")
    op.execute("ALTER TABLE pay.invoice DROP COLUMN rcm_tax_amount")
    op.execute("ALTER TABLE pay.invoice DROP COLUMN is_handwritten")
    op.execute("ALTER TABLE pay.vendor DROP COLUMN gst_vendor_type")
