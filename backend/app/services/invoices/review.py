"""Reviewing an extracted invoice: corrections, quick checks, submit and the other actions.

Every change keeps what the AI read (extracted_field.raw_value) next to what the person
entered (corrected_value, by whom, when) and writes an activity log entry.
"""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext, CurrentUser
from app.jobs import queue
from app.services import audit
from app.services.approvals import service as approvals
from app.services.bc_sync.mapping import bank_fingerprint, gstin_problem
from app.services.exceptions import sql as eq
from app.services.invoices import learning
from app.services.invoices import normalize as n
from app.services.invoices import sql as q
from app.services.invoices.extraction import (
    create_blank_invoice,
    find_buyer,
    find_item,
    find_same_invoice,
    find_vendor,
    supply_type,
    valid_state,
)
from app.services.itc import service as itc
from app.services.matching import service as matching

EDITABLE = ("needs_review",)
SUBMITTED = "validating"
CONFIDENT = Decimal("0.90")  # below this, a field is shown amber (and red below 0.70)
TOLERANCE = Decimal("1.00")  # rupees: rounding differences that are fine


class ReviewError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


# ------------------------------------------------------------------ editable fields

Parser = Callable[[str | None], Any]


def _text(value: str | None) -> str | None:
    return n.clean(value)


def _code(value: str | None) -> str | None:
    return n.clean_code(value)


def _currency(value: str | None) -> str:
    """B4: 'USD', '$', 'Rs' -> ISO code; empty = rupees."""
    if not n.clean(value):
        return "INR"
    found = n.currency(value)
    if found is None:
        raise ValueError("a currency code like INR, USD, EUR")
    return found


def _rate(value: str | None) -> Decimal:
    """B4: rupees per 1 unit of the invoice's currency; empty = 1."""
    rate = n.parse_number(value)
    if rate is None:
        if n.clean(value):
            raise ValueError("a number, e.g. 84.25")
        return Decimal(1)
    if rate <= 0:
        raise ValueError("must be more than 0")
    return rate


def _yes_no(value: str | None) -> bool:
    return n.yes(value)


def _hsn(value: str | None) -> str | None:
    code = n.clean_code(value)
    if code and (not code.isdigit() or len(code) > 8):
        raise ValueError("HSN/SAC is up to 8 digits")
    return code


# field name -> (column, parser). Values are typed as text on the screen.
HEADER_FIELDS: dict[str, tuple[str, Parser]] = {
    "vendor_name": ("vendor_name_printed", _text),
    "vendor_gstin": ("vendor_gstin", _code),
    "buyer_gstin": ("buyer_gstin", _code),
    "invoice_no": ("invoice_no", _text),
    "invoice_date": ("invoice_date", n.parse_date),
    "due_date": ("due_date", n.parse_date),
    "po_reference": ("po_reference", _text),
    "place_of_supply": ("place_of_supply_state", n.state_code),
    "taxable_amount": ("taxable_amount", n.parse_money),
    "cgst_amount": ("cgst_amount", n.parse_money),
    "sgst_amount": ("sgst_amount", n.parse_money),
    "igst_amount": ("igst_amount", n.parse_money),
    "cess_amount": ("cess_amount", n.parse_money),
    "round_off": ("round_off", n.parse_money),
    "grand_total": ("grand_total", n.parse_money),
    "bank_ifsc": ("bank_ifsc", _code),
    # B4
    "currency": ("currency", _currency),
    "exchange_rate": ("exchange_rate", _rate),
    "reverse_charge": ("reverse_charge", _yes_no),
}
LINE_FIELDS: dict[str, tuple[str, Parser]] = {
    "description": ("description", _text),
    "item_code": ("item_code_printed", _text),
    "hsn_sac_code": ("hsn_sac_code", _hsn),
    "qty": ("qty", n.parse_number),
    "uom": ("uom", _text),
    "unit_price": ("unit_price", n.parse_number),
    "taxable_amount": ("taxable_amount", n.parse_money),
    "gst_rate": ("gst_rate", n.parse_percent),
    "cgst_amount": ("cgst_amount", n.parse_money),
    "sgst_amount": ("sgst_amount", n.parse_money),
    "igst_amount": ("igst_amount", n.parse_money),
    "cess_amount": ("cess_amount", n.parse_money),
}
MONEY_COLUMNS = {
    "taxable_amount",
    "cgst_amount",
    "sgst_amount",
    "igst_amount",
    "cess_amount",
    "round_off",
    "grand_total",
}

# Column names come only from the dicts above (never from the request), so this is safe.
UPDATE_HEADER = {
    col: f"UPDATE pay.invoice SET {col} = :value WHERE id = :invoice_id"  # noqa: S608
    for col, _ in HEADER_FIELDS.values()
}
UPDATE_LINE = {
    col: f"UPDATE pay.invoice_line SET {col} = :value "  # noqa: S608
    "WHERE invoice_id = :invoice_id AND line_no = :line_no"
    for col, _ in LINE_FIELDS.values()
}
SET_VENDOR = "UPDATE pay.invoice SET vendor_id = :vendor_id WHERE id = :invoice_id"
# B1: a person chose the vendor (vendor_match shows how the vendor was recognised)
SET_VENDOR_BY_HAND = """
UPDATE pay.invoice
SET vendor_id = :vendor_id,
    vendor_match = CASE WHEN CAST(:vendor_id AS uuid) IS NULL THEN NULL ELSE 'manual' END
WHERE id = :invoice_id
"""
SET_DERIVED = """
UPDATE pay.invoice SET buyer_gst_registration_id = :buyer_id, supply_type = :supply_type
WHERE id = :invoice_id
"""
SET_BANK = """
UPDATE pay.invoice SET bank_account_hash = :hash, bank_account_last4 = :last4 WHERE id = :invoice_id
"""
SET_LINE_ITEM = (
    "UPDATE pay.invoice_line SET item_id = :item_id "
    "WHERE invoice_id = :invoice_id AND line_no = :line_no"
)


# ------------------------------------------------------------------ checks


@dataclass(frozen=True)
class Check:
    level: Literal["error", "warning", "info"]
    field: str | None
    message: str


def checks(
    invoice: Any, lines: Sequence[Any], fields: Sequence[Any], today: date | None = None
) -> list[Check]:
    """Quick checks shown while reviewing. Errors block Submit; warnings don't (A5 and A6
    do the full checks later)."""
    today = today or date.today()
    out: list[Check] = []

    if not invoice.invoice_no:
        out.append(Check("error", "invoice_no", "Invoice number is missing"))
    if not invoice.invoice_date:
        out.append(Check("error", "invoice_date", "Invoice date is missing"))
    elif invoice.invoice_date > today:
        out.append(Check("warning", "invoice_date", "Invoice date is in the future"))
    if (invoice.grand_total or 0) <= 0:
        out.append(Check("error", "grand_total", "Grand total is missing"))
    if invoice.due_date and invoice.invoice_date and invoice.due_date < invoice.invoice_date:
        out.append(Check("warning", "due_date", "Due date is before the invoice date"))

    if invoice.vendor_id is None:
        out.append(
            Check("warning", "vendor_no", "Vendor not found among BC vendors: pick the vendor")
        )
    # B4: foreign and unregistered vendors have no GSTIN; imports don't show ours either
    vendor_type = getattr(invoice, "gst_vendor_type", None) or "registered"
    if getattr(invoice, "is_handwritten", False):
        out.append(Check("info", None, "Handwritten bill: check every value against the image"))
    currency = getattr(invoice, "currency", "INR") or "INR"
    if currency != "INR" and Decimal(getattr(invoice, "exchange_rate", 1) or 1) == 1:
        out.append(
            Check(
                "error",
                "exchange_rate",
                f"Billed in {currency}: enter the exchange rate (rupees per 1 {currency})",
            )
        )
    if vendor_type in ("import", "unregistered"):
        if invoice.vendor_gstin:
            out.append(
                Check(
                    "warning",
                    "vendor_gstin",
                    f"The vendor is '{vendor_type}' in BC but the invoice shows a GSTIN",
                )
            )
    elif not invoice.vendor_gstin:
        out.append(Check("warning", "vendor_gstin", "Vendor GSTIN is missing"))
    elif problem := gstin_problem(invoice.vendor_gstin):
        out.append(Check("warning", "vendor_gstin", f"Vendor GSTIN looks wrong: {problem}"))
    if invoice.buyer_gst_registration_id is None and vendor_type != "import":
        out.append(
            Check("warning", "buyer_gstin", "Buyer GSTIN is not one of our GST registrations")
        )

    cgst, sgst, igst = (
        (invoice.cgst_amount or 0),
        (invoice.sgst_amount or 0),
        (invoice.igst_amount or 0),
    )
    if invoice.supply_type == "intra_state" and igst:
        out.append(
            Check("warning", "igst_amount", "Same-state supply should have CGST + SGST, not IGST")
        )
    if invoice.supply_type == "inter_state" and (cgst or sgst):
        out.append(
            Check("warning", "cgst_amount", "Inter-state supply should have IGST, not CGST + SGST")
        )
    if cgst != sgst:
        out.append(Check("warning", "sgst_amount", "CGST and SGST should be equal"))

    taxable = invoice.taxable_amount or 0
    expected = taxable + cgst + sgst + igst + (invoice.cess_amount or 0) + (invoice.round_off or 0)
    if invoice.grand_total and abs(expected - invoice.grand_total) > TOLERANCE:
        out.append(
            Check(
                "warning",
                "grand_total",
                f"Taxable value + taxes = {expected}, but grand total is {invoice.grand_total}",
            )
        )

    if not lines:
        out.append(Check("warning", None, "No item lines: add the lines from the invoice"))
    else:
        line_taxable = sum((line.taxable_amount or 0 for line in lines), Decimal(0))
        if abs(line_taxable - taxable) > TOLERANCE:
            out.append(
                Check(
                    "warning",
                    "taxable_amount",
                    f"Lines add up to {line_taxable}, but taxable value is {taxable}",
                )
            )
        for line in lines:
            if line.qty is not None and line.unit_price is not None:
                product = (line.qty * line.unit_price).quantize(Decimal("0.01"))
                if abs(product - (line.taxable_amount or 0)) > TOLERANCE:
                    out.append(
                        Check(
                            "warning",
                            f"line {line.line_no}",
                            f"Line {line.line_no}: qty x rate = {product}, "
                            f"taxable is {line.taxable_amount}",
                        )
                    )
            if not line.description:
                out.append(
                    Check(
                        "warning", f"line {line.line_no}", f"Line {line.line_no} has no description"
                    )
                )

    unsure = [
        f
        for f in fields
        if f.corrected_value is None and f.confidence is not None and f.confidence < CONFIDENT
    ]
    if unsure:
        out.append(
            Check(
                "info",
                None,
                f"{len(unsure)} value(s) read with low confidence: "
                "please check the amber/red fields",
            )
        )
    doubted = sorted(
        {
            f.field_name
            for f in unsure
            if getattr(f, "note", None) and getattr(f, "source", None) in ("page", "qr", None)
        }
    )
    if doubted:  # B1: the QR or Microsoft's model read something else
        out.append(
            Check(
                "warning",
                None,
                "A second reading disagrees on: " + ", ".join(doubted) + " (hover for details)",
            )
        )
    return out


# ------------------------------------------------------------------ reading


def load_invoice(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> Any:
    row = session.execute(
        text(q.GET_INVOICE), {"invoice_id": invoice_id, "company_id": company.company_id}
    ).first()
    if row is None:
        raise ReviewError(404, "Invoice not found")
    return row


def detail(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> dict[str, Any]:
    """Everything the review screen shows."""
    inv = load_invoice(session, company, invoice_id)
    lines = session.execute(text(q.GET_LINES), {"invoice_id": invoice_id}).all()
    fields = session.execute(text(q.GET_FIELDS), {"invoice_id": invoice_id}).all()
    duplicate_of = None
    if inv.status == "duplicate" and inv.vendor_id and inv.invoice_no and inv.invoice_date:
        same = find_same_invoice(
            session,
            company.company_id,
            inv.vendor_id,
            inv.document_type,
            inv.invoice_no,
            inv.invoice_date,
            inv.id,
        )
        duplicate_of = (
            None if same is None else {"invoice_id": same.id, "invoice_no": same.invoice_no}
        )

    def info(name: str, line_no: int | None = None) -> dict[str, Any] | None:
        for f in fields:
            if f.field_name == name and f.line_no == line_no:
                return {
                    "raw": f.raw_value,
                    "confidence": float(f.confidence) if f.confidence is not None else None,
                    "corrected": f.corrected_value is not None,
                    "corrected_by": f.corrected_by_name,
                    "corrected_at": f.corrected_at,
                    "page": f.page_no,
                    "box": f.bounding_box,
                    "source": getattr(f, "source", None),
                    "note": getattr(f, "note", None),
                }
        return None

    reading = session.execute(text(q.EXTRACTION_NOTES), {"invoice_id": invoice_id}).first()

    header = {name: _shown(getattr(inv, col)) for name, (col, _) in HEADER_FIELDS.items()}
    header["bank_account_no"] = f"XXXX{inv.bank_account_last4}" if inv.bank_account_last4 else None
    header["vendor_no"] = inv.vendor_no
    return {
        "id": inv.id,
        "status": inv.status,
        "document_type": inv.document_type,
        "document_id": inv.document_id,
        "filename": inv.original_filename,
        "content_type": inv.content_type,
        "vendor": {"vendor_no": inv.vendor_no, "name": inv.vendor_name} if inv.vendor_no else None,
        "supply_type": inv.supply_type,
        "gst_vendor_type": getattr(inv, "gst_vendor_type", None),  # B4
        "is_handwritten": bool(getattr(inv, "is_handwritten", False)),
        "rcm_tax_amount": getattr(inv, "rcm_tax_amount", None),
        "extraction_confidence": float(inv.extraction_confidence)
        if inv.extraction_confidence is not None
        else None,
        "duplicate_of": duplicate_of,
        "email": _email(session, invoice_id),  # came by email: from whom
        "vendor_match": getattr(inv, "vendor_match", None),
        "irn_status": getattr(inv, "irn_status", None),
        "reading": {
            "model": reading.model_id if reading else None,
            "notes": list(reading.notes or []) if reading else [],
        },
        "can_edit": inv.status in EDITABLE,
        "header": header,
        "fields": {name: info(name) for name in [*HEADER_FIELDS, "bank_account_no"]},
        "lines": [
            {
                "line_no": line.line_no,
                "item_no": line.item_no,
                "values": {
                    name: _shown(getattr(line, col)) for name, (col, _) in LINE_FIELDS.items()
                }
                | {"line_total": _shown(line.line_total)},
                "fields": {name: info(name, line.line_no) for name in LINE_FIELDS},
            }
            for line in lines
        ],
        "checks": [asdict(c) for c in checks(inv, lines, fields)],
        # B4b: where each line's cost goes in BC (worked out after matching)
        "dimensions": _dimensions(session, inv),
        "payment_hold": inv.payment_hold,
        "payment_hold_reason": inv.payment_hold_reason,
        "payment": {
            "status": inv.payment_status,
            "amount_paid": inv.amount_paid,
            "last_paid_at": inv.last_paid_at,
            "msme_pay_by_date": inv.msme_pay_by_date,
            "due_date": inv.due_date,
        },
        "itc": {"status": inv.itc_status, "latest": itc.for_invoice(session, invoice_id)},
        "validation": _validation(session, invoice_id),
        "matching": matching.view(session, company, inv),
        **approvals.invoice_view(session, inv),
        "exceptions": [
            dict(r._mapping) if hasattr(r, "_mapping") else dict(vars(r))
            for r in session.execute(text(eq.FOR_INVOICE), {"invoice_id": invoice_id})
        ],
    }


def _dimensions(session: Session, inv: Any) -> dict[str, Any]:
    from app.services.matching import dimensions

    rows = dimensions.for_invoice(session, inv.id)
    warnings = dimensions.warnings(session, inv.id) if inv.status not in EDITABLE else []
    return {"rows": rows, "warnings": warnings}


def _validation(session: Session, invoice_id: uuid.UUID) -> dict[str, Any] | None:
    run = session.execute(text(eq.LATEST_RUN), {"invoice_id": invoice_id}).first()
    if run is None:
        return None
    results = session.execute(text(eq.LATEST_RESULTS), {"invoice_id": invoice_id}).all()
    return {
        "outcome": run.outcome,
        "started_at": run.started_at,
        "results": [dict(r._mapping) if hasattr(r, "_mapping") else dict(vars(r)) for r in results],
    }


# ------------------------------------------------------------------ changes


def correct_field(
    session: Session,
    user: CurrentUser,
    invoice_id: uuid.UUID,
    field: str,
    value: str | None,
    line_no: int | None = None,
    *,
    bank_key: bytes,
) -> None:
    inv = _editable(session, user.company, invoice_id)
    if line_no is not None:
        _correct_line(session, user, inv, field, value, line_no)
        return

    before: Any
    after: Any
    if field == "vendor_no":
        vendor_id = None
        if n.clean(value):
            row = session.execute(
                text(q.FIND_VENDOR_BY_NO),
                {"company_id": user.company.company_id, "erp_no": n.clean(value)},
            ).first()
            if row is None:
                raise ReviewError(422, f"Vendor {value} not found")
            vendor_id = row.id
        _check_not_duplicate(session, user.company, inv, vendor_id=vendor_id)
        session.execute(
            text(SET_VENDOR_BY_HAND), {"vendor_id": vendor_id, "invoice_id": invoice_id}
        )
        before, after = inv.vendor_no, n.clean(value)
        stored = n.clean(value)
    elif field == "bank_account_no":
        account = n.digits(value)
        fingerprint, last4 = bank_fingerprint(account, bank_key) if account else (None, None)
        session.execute(
            text(SET_BANK), {"hash": fingerprint, "last4": last4, "invoice_id": invoice_id}
        )
        before = f"XXXX{inv.bank_account_last4}" if inv.bank_account_last4 else None
        stored = after = n.mask_account(account)
    elif field in HEADER_FIELDS:
        column, parser = HEADER_FIELDS[field]
        parsed = _parse(parser, value, field)
        if column in MONEY_COLUMNS and parsed is None:
            parsed = Decimal("0.00")
        if column == "place_of_supply_state" and parsed and valid_state(session, parsed) is None:
            raise ReviewError(422, f"Unknown state code {parsed}")
        if field in ("invoice_no", "invoice_date"):
            _check_not_duplicate(session, user.company, inv, **{field: parsed})
        session.execute(text(UPDATE_HEADER[column]), {"value": parsed, "invoice_id": invoice_id})
        before, after = _shown(getattr(inv, column)), _shown(parsed)
        stored = after
        if field in ("vendor_gstin", "buyer_gstin"):
            _refresh_derived(session, user.company, invoice_id, field, parsed)
    else:
        raise ReviewError(422, f"Field {field} can't be changed")

    _mark_corrected(session, user, invoice_id, None, field, stored, inv.vendor_id)
    audit.record(
        session,
        audit.actor_for(user),
        "invoice.field_corrected",
        "invoice",
        invoice_id,
        before={"field": field, "value": before},
        after={"field": field, "value": after},
    )


def add_line(session: Session, user: CurrentUser, invoice_id: uuid.UUID) -> int:
    _editable(session, user.company, invoice_id)
    line_no = int(session.execute(text(q.NEXT_LINE_NO), {"invoice_id": invoice_id}).scalar_one())
    session.execute(text(q.ADD_EMPTY_LINE), {"invoice_id": invoice_id, "line_no": line_no})
    audit.record(
        session,
        audit.actor_for(user),
        "invoice.line_added",
        "invoice",
        invoice_id,
        after={"line_no": line_no},
    )
    return line_no


def delete_line(session: Session, user: CurrentUser, invoice_id: uuid.UUID, line_no: int) -> None:
    _editable(session, user.company, invoice_id)
    row = session.execute(
        text(q.DELETE_LINE), {"invoice_id": invoice_id, "line_no": line_no}
    ).first()
    if row is None:
        raise ReviewError(404, f"Line {line_no} not found")
    audit.record(
        session,
        audit.actor_for(user),
        "invoice.line_deleted",
        "invoice",
        invoice_id,
        before={"line_no": line_no},
    )


def submit(session: Session, user: CurrentUser, invoice_id: uuid.UUID) -> None:
    inv = _editable(session, user.company, invoice_id)
    lines = session.execute(text(q.GET_LINES), {"invoice_id": invoice_id}).all()
    fields = session.execute(text(q.GET_FIELDS), {"invoice_id": invoice_id}).all()
    errors = [c.message for c in checks(inv, lines, fields) if c.level == "error"]
    if errors:
        raise ReviewError(422, "Can't submit yet: " + "; ".join(errors))
    _set_status(session, user, invoice_id, EDITABLE, SUBMITTED)
    queue.enqueue(
        session,
        "invoice.validate",
        {"invoice_id": str(invoice_id)},
        company_id=user.company.company_id,
        created_by=user.id,
        dedupe_key=f"invoice.validate:{invoice_id}",
    )
    audit.record(
        session,
        audit.actor_for(user),
        "invoice.submitted",
        "invoice",
        invoice_id,
        before={"status": inv.status},
        after={"status": SUBMITTED},
    )


def send_back(
    session: Session, user: CurrentUser, invoice_id: uuid.UUID, reason: str | None
) -> None:
    inv = load_invoice(session, user.company, invoice_id)
    _set_status(
        session, user, invoice_id, (SUBMITTED, "exception", "pending_approval"), "needs_review"
    )
    if inv.status == "pending_approval":  # its approval and draft debit notes no longer apply
        approvals.cancel_for_invoice(session, invoice_id)
    audit.record(
        session,
        audit.actor_for(user),
        "invoice.sent_back",
        "invoice",
        invoice_id,
        before={"status": inv.status},
        after={"status": "needs_review", "reason": reason},
    )


def mark_not_invoice(session: Session, user: CurrentUser, document_id: uuid.UUID) -> None:
    doc = _document(session, user.company, document_id)
    session.execute(
        text(q.SET_DOCUMENT_STATE),
        {
            "document_id": document_id,
            "status": "ignored",
            "document_type": "not_an_invoice",
            "page_count": None,
        },
    )
    invoice = session.execute(text(q.INVOICE_FOR_DOCUMENT), {"document_id": document_id}).first()
    if invoice is not None:
        _set_status(session, user, invoice.id, ("draft", "needs_review", "duplicate"), "cancelled")
        for exc in session.execute(text(eq.OPEN_FOR_INVOICE), {"invoice_id": invoice.id}).all():
            session.execute(
                text(eq.CLOSE),
                {
                    "status": "resolved",
                    "code": "cancelled",
                    "note": "Not an invoice",
                    "user_id": user.id,
                    "exception_id": exc.id,
                },
            )
    audit.record(
        session,
        audit.actor_for(user),
        "document.ignored",
        "document",
        document_id,
        before={"status": doc.status},
        after={"status": "ignored", "reason": "not an invoice"},
    )


def retry_extraction(session: Session, user: CurrentUser, document_id: uuid.UUID) -> None:
    doc = _document(session, user.company, document_id)
    if doc.status != "failed":
        raise ReviewError(409, "Only failed documents can be read again")
    session.execute(
        text(q.SET_DOCUMENT_STATE),
        {
            "document_id": document_id,
            "status": "received",
            "document_type": None,
            "page_count": None,
        },
    )
    queue.enqueue(
        session,
        "invoice.extract",
        {"document_id": str(document_id)},
        company_id=user.company.company_id,
        created_by=user.id,
        dedupe_key=f"invoice.extract:{document_id}",
    )
    audit.record(session, audit.actor_for(user), "document.retried", "document", document_id)


def enter_manually(session: Session, user: CurrentUser, document_id: uuid.UUID) -> uuid.UUID:
    """A blank invoice for a document the AI couldn't read or called "not an invoice"."""
    doc = _document(session, user.company, document_id)
    if session.execute(text(q.INVOICE_FOR_DOCUMENT), {"document_id": document_id}).first():
        raise ReviewError(409, "This document already has an invoice")
    if doc.status not in ("failed", "extracted", "ignored"):
        raise ReviewError(409, "Wait until reading has finished")
    invoice_id = create_blank_invoice(session, user.company, document_id)
    audit.record(
        session,
        audit.actor_for(user),
        "invoice.manual_entry",
        "invoice",
        invoice_id,
        after={"document_id": document_id},
    )
    return invoice_id


# ------------------------------------------------------------------ helpers


def _correct_line(
    session: Session, user: CurrentUser, inv: Any, field: str, value: str | None, line_no: int
) -> None:
    if field not in LINE_FIELDS:
        raise ReviewError(422, f"Line field {field} can't be changed")
    line_id = session.execute(
        text(q.GET_LINE_ID), {"invoice_id": inv.id, "line_no": line_no}
    ).first()
    if line_id is None:
        raise ReviewError(404, f"Line {line_no} not found")
    column, parser = LINE_FIELDS[field]
    parsed = _parse(parser, value, field)
    if column in MONEY_COLUMNS and parsed is None:
        parsed = Decimal("0.00")
    if column == "description" and parsed is None:
        parsed = ""
    params = {"value": parsed, "invoice_id": inv.id, "line_no": line_no}
    session.execute(text(UPDATE_LINE[column]), params)
    if column in MONEY_COLUMNS:
        session.execute(text(q.RECALC_LINE_TOTAL), {"invoice_id": inv.id, "line_no": line_no})
    if column in ("item_code_printed", "description"):
        lines = {
            line.line_no: line
            for line in session.execute(text(q.GET_LINES), {"invoice_id": inv.id})
        }
        line = lines[line_no]
        item_id = find_item(
            session, user.company.company_id, line.item_code_printed, line.description or ""
        )
        session.execute(
            text(SET_LINE_ITEM), {"item_id": item_id, "invoice_id": inv.id, "line_no": line_no}
        )
    _mark_corrected(session, user, inv.id, line_id.id, field, _shown(parsed), inv.vendor_id)
    audit.record(
        session,
        audit.actor_for(user),
        "invoice.field_corrected",
        "invoice",
        inv.id,
        after={"field": field, "line_no": line_no, "value": _shown(parsed)},
    )


def _refresh_derived(
    session: Session, company: CompanyContext, invoice_id: uuid.UUID, field: str, gstin: str | None
) -> None:
    """A changed GSTIN can identify the vendor or our registration, and changes the supply type."""
    inv = load_invoice(session, company, invoice_id)
    if field == "vendor_gstin" and gstin:
        vendor_id = find_vendor(session, company.company_id, gstin, None)
        if vendor_id is not None and vendor_id != inv.vendor_id:
            _check_not_duplicate(session, company, inv, vendor_id=vendor_id)
            session.execute(text(SET_VENDOR), {"vendor_id": vendor_id, "invoice_id": invoice_id})
    session.execute(
        text(SET_DERIVED),
        {
            "buyer_id": find_buyer(session, company.company_id, inv.buyer_gstin),
            "supply_type": supply_type(inv.vendor_gstin, inv.buyer_gstin),
            "invoice_id": invoice_id,
        },
    )


def _email(session: Session, invoice_id: uuid.UUID) -> dict[str, Any] | None:
    from app.services import email_intake  # (it imports this package)

    return email_intake.for_invoice(session, invoice_id)


def _check_not_duplicate(
    session: Session, company: CompanyContext, inv: Any, **changes: Any
) -> None:
    """The same vendor can't have the same invoice number twice in one financial year."""
    vendor_id = changes.get("vendor_id", inv.vendor_id)
    invoice_no = changes.get("invoice_no", inv.invoice_no)
    invoice_date = changes.get("invoice_date", inv.invoice_date)
    if not (vendor_id and invoice_no and invoice_date):
        return
    same = find_same_invoice(
        session, company.company_id, vendor_id, inv.document_type, invoice_no, invoice_date, inv.id
    )
    if same is not None:
        raise ReviewError(
            409, f"This vendor already has invoice {same.invoice_no} in this financial year"
        )


def _mark_corrected(
    session: Session,
    user: CurrentUser,
    invoice_id: uuid.UUID,
    line_id: Any,
    field: str,
    value: str | None,
    vendor_id: uuid.UUID | None = None,
) -> None:
    params = {
        "invoice_id": invoice_id,
        "line_id": line_id,
        "field_name": field,
        "value": value,
        "user_id": user.id,
    }
    before = session.execute(text(q.FIELD_AS_READ), params).first()
    if session.execute(text(q.MARK_FIELD_CORRECTED), params).first() is None:
        session.execute(text(q.INSERT_CORRECTED_FIELD), params)
    # B4b: remember the correction for this vendor (or switch off a lesson that was undone)
    scope = "line" if line_id is not None else "header"
    if before is not None and before.source == "learned":
        if learning.key(field, value) == learning.key(field, before.raw_value):
            learning.undo(session, vendor_id, scope, field, before.raw_value,
                          before.normalized_value)  # fmt: skip
        return
    read = before.normalized_value if before is not None else None
    learning.record(session, vendor_id, invoice_id, scope, field, read, value,
                    before.source if before is not None else None)  # fmt: skip


def _parse(parser: Parser, value: str | None, field: str) -> Any:
    try:
        parsed = parser(value)
    except ValueError as exc:
        raise ReviewError(422, f"{field}: {exc}") from exc
    if parsed is None and n.clean(value):
        raise ReviewError(422, f"{field}: can't read {value!r}")
    return parsed


def _editable(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> Any:
    inv = load_invoice(session, company, invoice_id)
    if inv.status not in EDITABLE:
        raise ReviewError(409, f"Invoice is '{inv.status}': it can't be changed now")
    return inv


def _document(session: Session, company: CompanyContext, document_id: uuid.UUID) -> Any:
    doc = session.execute(
        text(q.GET_DOCUMENT), {"document_id": document_id, "company_id": company.company_id}
    ).first()
    if doc is None:
        raise ReviewError(404, "Document not found")
    return doc


def _set_status(
    session: Session, user: CurrentUser, invoice_id: uuid.UUID, allowed: tuple[str, ...], to: str
) -> None:
    row = session.execute(
        text(q.SET_INVOICE_STATUS),
        {
            "invoice_id": invoice_id,
            "company_id": user.company.company_id,
            "from_statuses": list(allowed),
            "to_status": to,
        },
    ).first()
    if row is None:
        raise ReviewError(
            409, f"Not possible in the invoice's current status (needs: {', '.join(allowed)})"
        )


def _shown(value: Any) -> str | None:
    """Values as text for the screen: dates ISO, Decimals exact."""
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value)
