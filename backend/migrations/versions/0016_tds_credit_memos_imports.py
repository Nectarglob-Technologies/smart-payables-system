"""TDS, credit memos and imports into BC (B6b).

- invoice_line.tds_section / tds_rate / tds_nature / tds_source: the TDS section suggested by
  the rule table tds_sections ('rule') or chosen by Tax ('manual'; no section = no TDS)
- invoice.tds_section / tds_rate / tds_amount (already in the schema) now filled: the main
  section and the TDS we expect BC to deduct; new erp_tds_amount (what BC deducted),
  erp_exchange_rate (BC's rate for a foreign-currency invoice)
- debit_note.status 'in_erp' (credit memo created in BC, to be posted there),
  erp_document_no, erp_gst_amount
- bill_of_entry.erp_document_no: the customs-duty purchase invoice made for it in BC
- outbox message type 'post_customs_duty'; exception types 'tds' and 'exchange_rate';
  rule table tds_sections

Revision ID: 0016_tds_credit_memos_imports
Revises: 0015_erp_posting
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0016_tds_credit_memos_imports"
down_revision: str | None = "0015_erp_posting"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EXCEPTION_TYPES = (
    "'gst', 'duplicate', 'bank_change', 'price_variance', 'quantity_variance', 'missing_po', "
    "'missing_receipt', 'vendor_unknown', 'low_confidence', 'itc_risk', 'msme_due', "
    "'posting_failed', 'other', 'po_problem', 'invoice_date'"
)
RULE_KEYS = (
    "'approval_matrix', 'match_tolerance', 'exception_routing', 'tds_section', "
    "'duplicate_threshold', 'auto_approval', 'resolution_reasons', 'reverse_charge_services'"
)
MESSAGE_TYPES = (
    "'create_purchase_invoice', 'post_purchase_invoice', 'create_credit_memo', "
    "'update_invoice_status', 'set_payment_hold', 'release_payment_hold'"
)
NOTE_STATUSES = (
    "'draft', 'pending_approval', 'approved', 'posted', 'sent_to_vendor', "
    "'vendor_credit_note_received', 'cancelled'"
)


def _check(table: str, name: str, column: str, values: str) -> None:
    op.execute(f"ALTER TABLE pay.{table} DROP CONSTRAINT IF EXISTS {name}")
    op.execute(f"ALTER TABLE pay.{table} ADD CONSTRAINT {name} CHECK ({column} IN ({values}))")


def upgrade() -> None:
    op.execute("""
        ALTER TABLE pay.invoice_line
            ADD COLUMN tds_section text,
            ADD COLUMN tds_rate    numeric(7,4),
            ADD COLUMN tds_nature  text,
            ADD COLUMN tds_source  text CHECK (tds_source IN ('rule', 'manual'))
    """)
    op.execute("""
        ALTER TABLE pay.invoice
            ADD COLUMN erp_tds_amount    pay.money,
            ADD COLUMN erp_exchange_rate numeric(18,6)
    """)
    op.execute("""
        ALTER TABLE pay.debit_note
            ADD COLUMN erp_document_no text,
            ADD COLUMN erp_gst_amount  pay.money
    """)
    op.execute("ALTER TABLE pay.bill_of_entry ADD COLUMN erp_document_no text")
    _check("debit_note", "debit_note_status_check", "status", f"{NOTE_STATUSES}, 'in_erp'")
    _check(
        "outbox_message",
        "outbox_message_message_type_check",
        "message_type",
        f"{MESSAGE_TYPES}, 'post_customs_duty'",
    )
    _check(
        "invoice_exception",
        "invoice_exception_exception_type_check",
        "exception_type",
        f"{EXCEPTION_TYPES}, 'tds', 'exchange_rate'",
    )
    _check("rule_set", "rule_set_rule_key_check", "rule_key", f"{RULE_KEYS}, 'tds_sections'")


def downgrade() -> None:
    op.execute("DELETE FROM pay.rule_set WHERE rule_key = 'tds_sections'")
    _check("rule_set", "rule_set_rule_key_check", "rule_key", RULE_KEYS)
    op.execute(
        "UPDATE pay.invoice_exception SET exception_type = 'other' "
        "WHERE exception_type IN ('tds', 'exchange_rate')"
    )
    _check(
        "invoice_exception", "invoice_exception_exception_type_check", "exception_type",
        EXCEPTION_TYPES,
    )  # fmt: skip
    op.execute("DELETE FROM pay.outbox_message WHERE message_type = 'post_customs_duty'")
    _check("outbox_message", "outbox_message_message_type_check", "message_type", MESSAGE_TYPES)
    op.execute("UPDATE pay.debit_note SET status = 'approved' WHERE status = 'in_erp'")
    _check("debit_note", "debit_note_status_check", "status", NOTE_STATUSES)
    op.execute("ALTER TABLE pay.bill_of_entry DROP COLUMN erp_document_no")
    op.execute("ALTER TABLE pay.debit_note DROP COLUMN erp_document_no, DROP COLUMN erp_gst_amount")
    op.execute("ALTER TABLE pay.invoice DROP COLUMN erp_tds_amount, DROP COLUMN erp_exchange_rate")
    op.execute(
        "ALTER TABLE pay.invoice_line DROP COLUMN tds_section, DROP COLUMN tds_rate, "
        "DROP COLUMN tds_nature, DROP COLUMN tds_source"
    )
