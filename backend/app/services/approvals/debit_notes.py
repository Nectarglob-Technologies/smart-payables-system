"""Debit notes: recovering a difference decided in matching (A6) from the vendor.

Created automatically from the differences marked "Debit note" (price: difference x quantity;
quantity: extra quantity x rate), with GST of the same type and rate as the invoice line.
Numbered per financial year (DN/26-27/0001), approved by the AP manager (approval_matrix),
then posted to BC as a purchase credit memo after the invoice itself is posted.
"""

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext
from app.services import audit
from app.services.approvals import sql as q

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


REASONS = {
    "price": "price difference",
    "quantity": "quantity",
    "missing_po_line": "lines not ordered",
    "extra_charge": "charges not accepted",
}


def financial_year(on: date) -> str:
    """Indian financial year label: 7 Dec 2026 -> '26-27'; 15 Mar 2027 -> '26-27'."""
    start = on.year if on.month >= 4 else on.year - 1
    return f"{start % 100:02d}-{(start + 1) % 100:02d}"


def next_number(session: Session, company_id: uuid.UUID, on: date) -> str:
    prefix = f"DN/{financial_year(on)}/"
    session.execute(text(q.LOCK_SERIES), {"key": f"debit_note:{company_id}:{prefix}"})
    last = session.execute(
        text(q.LAST_NUMBER), {"company_id": company_id, "prefix": prefix + "%"}
    ).scalar()
    number = int(str(last).rsplit("/", 1)[1]) + 1 if last else 1
    return f"{prefix}{number:04d}"


def split_gst(
    taxable: Decimal, rate: Decimal, intra_state: bool
) -> tuple[Decimal, Decimal, Decimal]:
    """(cgst, sgst, igst) for a taxable amount, like the invoice: same state = half each."""
    if intra_state:
        half = (taxable * rate / 200).quantize(CENT, rounding=ROUND_HALF_UP)
        return half, half, ZERO
    return ZERO, ZERO, (taxable * rate / 100).quantize(CENT, rounding=ROUND_HALF_UP)


def line_from_variance(v: Any) -> dict[str, Any]:
    """What one difference becomes on the debit note."""
    if v.variance_type == "price":
        per_unit = Decimal(v.actual_value) - Decimal(v.expected_value)
        qty = (
            (Decimal(v.variance_amount) / per_unit).quantize(Decimal("0.001")) if per_unit else None
        )
        return {
            "description": f"Price difference on {v.description}: billed {_n(v.actual_value)}, "
            f"PO rate {_n(v.expected_value)}",
            "qty": qty,
            "unit_price": per_unit,
        }
    if v.variance_type in ("missing_po_line", "extra_charge"):  # B2: a line not paid at all
        word = "Charge" if v.variance_type == "extra_charge" else "Line"
        return {
            "description": f"{word} not ordered, not accepted: {v.description}",
            "qty": v.qty,
            "unit_price": v.unit_price,
        }
    extra = (
        (Decimal(v.actual_value) - Decimal(v.expected_value or 0))
        if v.actual_value is not None
        else None
    )
    return {
        "description": f"Quantity billed but not received / already invoiced: {v.description}",
        "qty": extra,
        "unit_price": v.unit_price,
    }


def create_for_invoice(
    session: Session, company: CompanyContext, invoice_id: uuid.UUID
) -> list[uuid.UUID]:
    """Debit notes for this invoice's "debit note" decisions that don't have one yet."""
    from app.services.approvals import service as approvals  # (approvals imports this module)

    variances = session.execute(text(q.NEW_DEBIT_NOTE_VARIANCES), {"invoice_id": invoice_id}).all()
    if not variances:
        return []
    invoice = session.execute(
        text(q.INVOICE), {"invoice_id": invoice_id, "company_id": company.company_id}
    ).one()
    if invoice.vendor_id is None:
        return []
    intra = invoice.supply_type == "intra_state"
    today = date.today()
    number = next_number(session, company.company_id, today)
    lines = []
    for v in variances:
        taxable = Decimal(v.variance_amount)
        rate = Decimal(v.gst_rate or 0)
        cgst, sgst, igst = split_gst(taxable, rate, intra)
        lines.append(
            {
                "variance_id": v.id,
                "invoice_line_id": v.invoice_line_id,
                **line_from_variance(v),
                "taxable": taxable,
                "gst_rate": rate,
                "cgst": cgst,
                "sgst": sgst,
                "igst": igst,
                "total": taxable + cgst + sgst + igst,
            }
        )
    totals = {
        k: sum((line[k] for line in lines), ZERO)
        for k in ("taxable", "cgst", "sgst", "igst", "total")
    }
    reasons = sorted({REASONS.get(v.variance_type, "quantity") for v in variances})
    debit_note_id = session.execute(
        text(q.INSERT_DEBIT_NOTE),
        {
            "company_id": company.company_id,
            "vendor_id": invoice.vendor_id,
            "invoice_id": invoice_id,
            "number": number,
            "date": today,
            "reason": f"Against invoice {invoice.invoice_no}: " + ", ".join(reasons),
            **totals,
            "created_by": variances[0].resolved_by,
        },
    ).scalar_one()
    for line_no, line in enumerate(lines, start=1):
        session.execute(
            text(q.INSERT_DEBIT_NOTE_LINE),
            {"debit_note_id": debit_note_id, "line_no": line_no, **line},
        )
    audit.record(
        session,
        audit.system_actor(company, "job"),
        "debit_note.created",
        "debit_note",
        debit_note_id,
        after={"number": number, "invoice_id": invoice_id, "total": totals["total"]},
    )
    approvals.start_approval(
        session, company, "debit_note", uuid.UUID(str(debit_note_id)), totals["total"]
    )
    return [uuid.UUID(str(debit_note_id))]


def net_payable(session: Session, invoice: Any) -> Decimal:
    notes = session.execute(text(q.DEBIT_NOTES_FOR_INVOICE), {"invoice_id": invoice.id}).all()
    recovered = sum((n.total_amount for n in notes if n.status != "cancelled"), ZERO)
    return Decimal(invoice.grand_total) - recovered


def _n(value: Any) -> str:
    return f"{Decimal(value).normalize():f}" if value is not None else "—"
