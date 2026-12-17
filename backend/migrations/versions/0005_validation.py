"""Validation (A5): GST rates for the HSN/SAC codes in our test data, and three indexes.

Only the codes our fake BC items and sample invoices use. Each rate has its own date range,
so an invoice is checked against the rate on its invoice date. The full official list can be
loaded later into the same tables.

Revision ID: 0005_validation
Revises: 0004_invoice_intake
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_validation"
down_revision: str | None = "0004_invoice_intake"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CODES = [
    ("7208", "hsn", "Flat-rolled products of iron or non-alloy steel"),
    ("7214", "hsn", "Bars and rods of iron or non-alloy steel"),
    ("7318", "hsn", "Screws, bolts, nuts and similar articles of iron or steel"),
    ("481910", "hsn", "Cartons, boxes and cases of corrugated paper or paperboard"),
    ("998313", "sac", "Information technology (IT) consulting and support services"),
]
RATES = [  # code, GST %, from, to, note
    ("7208", 18, "2017-07-01", None, "GST launch rate"),
    ("7214", 18, "2017-07-01", None, "GST launch rate"),
    ("7318", 18, "2017-07-01", None, "GST launch rate"),
    ("481910", 12, "2017-07-01", "2025-09-21", "Before the September 2025 rate changes"),
    ("481910", 5, "2025-09-22", None, "Notification 9/2025-Central Tax (Rate), from 22-09-2025"),
    ("998313", 18, "2017-07-01", None, "GST launch rate"),
]


def _lit(value: object) -> str:
    return "NULL" if value is None else "'" + str(value).replace("'", "''") + "'"


def upgrade() -> None:
    for code, kind, description in CODES:
        op.execute(
            "INSERT INTO pay.hsn_sac (code, kind, description) "
            f"VALUES ({_lit(code)}, {_lit(kind)}, {_lit(description)}) ON CONFLICT (code) DO NOTHING"
        )
    for code, rate, start, end, note in RATES:
        op.execute(
            "INSERT INTO pay.hsn_sac_rate (hsn_sac_code, gst_rate, effective_from, effective_to, source_note) "
            f"VALUES ({_lit(code)}, {rate}, {_lit(start)}, {_lit(end)}, {_lit(note)}) "
            "ON CONFLICT (hsn_sac_code, effective_from) DO NOTHING"
        )
    # (The exception queue and validation run indexes already exist in the baseline schema.)
    op.execute("CREATE INDEX ix_validation_result_run ON pay.validation_result (validation_run_id)")
    op.execute(
        "CREATE INDEX ix_bank_alert_vendor ON pay.bank_change_alert (vendor_id, new_account_hash)"
    )
    op.execute(
        "CREATE INDEX ix_duplicate_candidate_other ON pay.duplicate_candidate (candidate_invoice_id)"
    )


def downgrade() -> None:
    for name in (
        "ix_duplicate_candidate_other",
        "ix_bank_alert_vendor",
        "ix_validation_result_run",
    ):
        op.execute(f"DROP INDEX pay.{name}")
    codes = ", ".join(_lit(c[0]) for c in CODES)
    op.execute(f"DELETE FROM pay.hsn_sac_rate WHERE hsn_sac_code IN ({codes})")
    op.execute(f"DELETE FROM pay.hsn_sac WHERE code IN ({codes})")
