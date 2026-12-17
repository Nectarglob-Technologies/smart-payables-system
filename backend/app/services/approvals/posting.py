"""Posting to BC through the outbox (job "outbox.send").

The posting message is written in the same transaction as the approval, so a crash can't lose
it, and its idempotency key means BC never gets the same invoice twice. The worker sends it;
failures retry (30 s, 2 min, 10 min); after the last attempt a "posting failed" exception
goes to the AP manager, who can retry.
"""

import json
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext
from app.integrations.erp.base import ErpWriter
from app.jobs import queue
from app.services import audit
from app.services.approvals import sql as q
from app.services.exceptions import service as exceptions

MAX_ATTEMPTS = 4
HOLD_MESSAGES = ("set_payment_hold", "release_payment_hold")


def queue_invoice(
    session: Session, company: CompanyContext, invoice_id: uuid.UUID
) -> uuid.UUID | None:
    invoice = session.execute(
        text(q.INVOICE_FOR_POSTING), {"invoice_id": invoice_id, "company_id": company.company_id}
    ).one()
    lines: list[dict[str, Any]] = []
    rows = session.execute(text(q.POSTING_LINES), {"invoice_id": invoice_id}).all()
    dims = defaultdict(list)  # B6a: Division / Location per line (B4b)
    for d in session.execute(text(q.POSTING_DIMENSIONS), {"invoice_id": invoice_id}):
        dims[d.invoice_line_id].append(d)
    charges = defaultdict(list)  # B6a: charges spread over receipt lines (B2)
    for c in session.execute(text(q.POSTING_CHARGES), {"invoice_id": invoice_id}):
        charges[c.invoice_line_id].append(c)
    for line_id in dict.fromkeys(r.invoice_line_id for r in rows):
        parts = [r for r in rows if r.invoice_line_id == line_id]
        first = parts[0]
        price = (
            first.unit_price
            if first.unit_price is not None
            else first.taxable_amount / (first.qty or 1)
        )
        mine = dims.get(line_id, [])
        base = {
            "invoice_line_no": first.line_no,
            "type": "item" if first.item_no else "gl_account",
            "item_no": first.item_no,
            "gl_account_no": first.gl_account_no,
            "description": first.description,
            "unit_cost": str(price),
            "hsn": first.hsn_sac_code,
            "gst_group_code": first.gst_group_code,
            "gst_rate": str(first.gst_rate) if first.gst_rate is not None else None,
            # the place the line's cost goes; "manual" = a person chose it (overrides BC's)
            "dimensions": _dimensions(mine),
        }
        spread = charges.get(line_id)
        if spread:  # a charge spread over receipt lines: an item charge (or a G/L line)
            total = sum((Decimal(c.amount) for c in spread), Decimal(0)) or Decimal(1)
            lines.append(
                base
                | {
                    "type": "charge" if spread[0].treatment == "item_charge" else "gl_account",
                    "qty": "1",
                    "unit_cost": str(first.taxable_amount),
                    "receipt_no": None,
                    "assignments": [
                        {"receipt_no": c.receipt_no, "receipt_line_no": c.receipt_line_no,
                         "share": str((Decimal(c.amount) / total).quantize(Decimal("0.00001")))}
                        for c in spread
                    ],
                }
            )  # fmt: skip
            continue
        allocated = Decimal(0)
        for p in parts:
            if p.receipt_no:
                lines.append(
                    base
                    | {
                        "qty": str(p.qty_allocated),
                        "receipt_no": p.receipt_no,
                        "receipt_line_no": p.receipt_line_no,
                        "po_no": p.po_no,
                        "po_line_no": p.po_line_no,
                    }
                )
                allocated += Decimal(p.qty_allocated)
        rest = Decimal(first.qty or 1) - allocated
        if rest > 0:  # e.g. an accepted charge that isn't on any PO
            lines.append(base | {"qty": str(rest), "receipt_no": None})
    locations = [d for rows_ in dims.values() for d in rows_ if d.location_code]
    payload = {
        "idempotency_key": f"post_purchase_invoice:{invoice_id}",
        "vendor_no": invoice.vendor_no,
        "vendor_invoice_no": invoice.invoice_no,
        "invoice_date": str(invoice.invoice_date),
        "posting_date": str(today_in_india()),  # B6a: the day it's approved and sent
        "due_date": _due_date(invoice),
        "buyer_gstin": invoice.buyer_gstin,
        "currency": getattr(invoice, "currency", "INR") or "INR",
        # B6a: the header location (its GST registration): where most of the cost goes
        "location_code": max(locations, key=lambda d: d.amount).location_code
        if locations
        else None,
        "total": str(invoice.grand_total),
        "payment_hold": bool(invoice.payment_hold),
        "lines": lines,
    }
    message_id = _outbox(session, company, "post_purchase_invoice", "invoice", invoice_id, payload)
    session.execute(text(q.SET_INVOICE_STATUS), {"status": "posting", "invoice_id": invoice_id})
    return message_id


def queue_credit_memo(
    session: Session, company: CompanyContext, debit_note_id: uuid.UUID
) -> uuid.UUID | None:
    note = session.execute(
        text(q.GET_DEBIT_NOTE), {"debit_note_id": debit_note_id, "company_id": company.company_id}
    ).one()
    if note.invoice_status != "posted" or not note.invoice_posted_no:
        return None  # sent after the invoice itself is posted
    lines = session.execute(text(q.DEBIT_NOTE_LINES), {"debit_note_id": debit_note_id}).all()
    payload = {
        "idempotency_key": f"create_credit_memo:{debit_note_id}",
        "vendor_no": note.vendor_no,
        "debit_note_no": note.debit_note_no,
        "date": str(note.debit_note_date),
        "applies_to_posted_no": note.invoice_posted_no,
        "total": str(note.total_amount),
        "lines": [
            {
                "description": line.description,
                "taxable": str(line.taxable_amount),
                "gst_rate": str(line.gst_rate),
            }
            for line in lines
        ],
    }
    return _outbox(session, company, "create_credit_memo", "debit_note", debit_note_id, payload)


def send(
    session: Session,
    company: CompanyContext,
    message_id: uuid.UUID,
    writer: ErpWriter,
    *,
    final_attempt: bool,
) -> dict[str, Any]:
    msg = session.execute(
        text(q.GET_OUTBOX), {"message_id": message_id, "company_id": company.company_id}
    ).first()
    if msg is None:
        raise LookupError(f"Outbox message {message_id} not found")
    if msg.status == "sent":
        return {"skipped": "already sent"}
    session.execute(text(q.OUTBOX_PROCESSING), {"message_id": message_id})
    session.commit()
    try:
        if msg.message_type == "post_purchase_invoice":
            doc = writer.post_purchase_invoice(msg.payload)
        elif msg.message_type == "create_credit_memo":
            doc = writer.create_credit_memo(msg.payload)
        elif msg.message_type in HOLD_MESSAGES:
            doc = writer.set_payment_hold(msg.payload)
        else:
            raise ValueError(f"Unknown message type {msg.message_type}")
    except Exception as exc:
        session.rollback()
        error = f"{type(exc).__name__}: {exc}"[:2000]
        session.execute(
            text(q.OUTBOX_FAILED),
            {
                "status": "dead" if final_attempt else "failed",
                "error": error,
                "message_id": message_id,
            },
        )
        if final_attempt:
            invoice_id = (
                msg.aggregate_id
                if msg.aggregate_type == "invoice"
                else _invoice_of_note(session, msg.aggregate_id)
            )
            what = (
                "Payment hold change for this invoice"
                if msg.message_type in HOLD_MESSAGES
                else "Invoice"
                if msg.aggregate_type == "invoice"
                else f"Debit note {msg.payload.get('debit_note_no')}"
            )
            exceptions.open_exception(
                session,
                company.company_id,
                invoice_id,
                "posting_failed",
                f"{what} could not be posted to BC after {MAX_ATTEMPTS} attempts: {error}",
                source_table="outbox_message",
                source_id=message_id,
            )
        session.commit()
        raise

    session.execute(text(q.OUTBOX_SENT), {"message_id": message_id})
    actor = audit.system_actor(company, "job")
    if msg.message_type in HOLD_MESSAGES:
        audit.record(
            session,
            actor,
            f"invoice.{msg.message_type}",
            "invoice",
            msg.aggregate_id,
            after={"bc_posted_no": doc.posted_no},
        )
        return {"sent": msg.message_type, "bc_posted_no": doc.posted_no}
    if msg.aggregate_type == "invoice" and not doc.posted:
        # B6a (ERP_POST_MODE=create): created in BC; an accountant posts it there and the BC
        # sync finishes it (mark_posted)
        session.execute(
            text(q.INVOICE_IN_ERP),
            {"document_no": doc.document_no, "invoice_id": msg.aggregate_id},
        )
        audit.record(session, actor, "invoice.created_in_erp", "invoice", msg.aggregate_id,
                     after={"bc_document_no": doc.document_no})  # fmt: skip
        return {"sent": msg.message_type, "bc_document_no": doc.document_no, "posted": False}
    if msg.aggregate_type == "invoice":
        mark_posted(
            session, company, msg.aggregate_id, doc.document_no, doc.posted_no, doc.gst_amount,
            sent_with_hold=bool(msg.payload.get("payment_hold")),
        )  # fmt: skip
    else:
        session.execute(
            text(q.DEBIT_NOTE_POSTED),
            {"posted_no": doc.posted_no, "debit_note_id": msg.aggregate_id},
        )
        audit.record(
            session,
            actor,
            "debit_note.posted",
            "debit_note",
            msg.aggregate_id,
            after={"bc_credit_memo_no": doc.posted_no},
        )
    return {
        "sent": msg.message_type,
        "bc_document_no": doc.document_no,
        "bc_posted_no": doc.posted_no,
    }


def mark_posted(
    session: Session,
    company: CompanyContext,
    invoice_id: uuid.UUID,
    document_no: str,
    posted_no: str,
    gst_amount: Decimal | None = None,
    *,
    sent_with_hold: bool,
) -> None:
    """The invoice is posted in BC (by us, or by an accountant after ERP_POST_MODE=create):
    receipts and PO lines count as invoiced, BC's GST is compared with the invoice, a payment
    hold changed meanwhile is sent, and approved debit notes go to BC."""
    session.execute(
        text(q.INVOICE_POSTED),
        {"document_no": document_no, "posted_no": posted_no, "invoice_id": invoice_id},
    )
    session.execute(text(q.MARK_RECEIPTS_INVOICED), {"invoice_id": invoice_id})
    session.execute(text(q.MARK_PO_LINES_INVOICED), {"invoice_id": invoice_id})
    audit.record(
        session,
        audit.system_actor(company, "job"),
        "invoice.posted",
        "invoice",
        invoice_id,
        after={"bc_document_no": document_no, "bc_posted_no": posted_no,
               "bc_gst": str(gst_amount) if gst_amount is not None else None},
    )  # fmt: skip
    session.flush()
    if gst_amount is not None:
        compare_gst(session, company, invoice_id, gst_amount)
    _hold_changed_while_posting(session, company, invoice_id, sent_with_hold)
    for note in session.execute(text(q.APPROVED_DEBIT_NOTES), {"invoice_id": invoice_id}).all():
        queue_credit_memo(session, company, note.id)


GST_TOLERANCE = Decimal("1.00")


def compare_gst(
    session: Session, company: CompanyContext, invoice_id: uuid.UUID, bc_gst: Decimal
) -> None:
    """B6a: the GST BC calculated vs the invoice (or, under reverse charge, the GST we pay
    ourselves). More than Rs 1 apart: an exception for Tax (the credit claimed must match)."""
    session.execute(text(q.SET_ERP_GST), {"gst": bc_gst, "invoice_id": invoice_id})
    inv = session.execute(
        text(q.INVOICE_FOR_POSTING), {"invoice_id": invoice_id, "company_id": company.company_id}
    ).one()
    ours = sum(
        (Decimal(getattr(inv, k, 0) or 0) for k in ("cgst_amount", "sgst_amount", "igst_amount")),
        Decimal(0),
    ) + Decimal(getattr(inv, "rcm_tax_amount", 0) or 0)  # fmt: skip
    if abs(Decimal(bc_gst) - ours) > GST_TOLERANCE:
        exceptions.open_exception(
            session,
            company.company_id,
            invoice_id,
            "gst",
            f"BC calculated GST of Rs {bc_gst} on the posted invoice {inv.erp_posted_document_no}, "
            f"but the invoice shows Rs {ours}: check BC's GST setup (GST group, HSN/SAC, "
            "location) before claiming the credit",
        )


def finish_from_erp(
    session: Session,
    company: CompanyContext,
    document_no: str,
    posted_no: str,
    gst_amount: Decimal | None,
) -> bool:
    """B6a: the BC sync found a posted invoice made from one of our drafts (Pre-Assigned No.):
    the invoice created with ERP_POST_MODE=create is posted now."""
    row = session.execute(
        text(q.IN_ERP_BY_DOCUMENT),
        {"company_id": company.company_id, "document_no": document_no},
    ).first()
    if row is None:
        return False
    sent = session.execute(
        text(q.SENT_WITH_HOLD), {"invoice_id": row.id}
    ).scalar()  # what the hold was when the draft was made
    mark_posted(session, company, row.id, document_no, posted_no, gst_amount,
                sent_with_hold=bool(sent))  # fmt: skip
    return True


def retry(
    session: Session, company: CompanyContext, message_id: uuid.UUID, user_id: uuid.UUID | None
) -> None:
    if session.execute(text(q.OUTBOX_RETRY), {"message_id": message_id}).first() is None:
        raise LookupError("Nothing to retry: the message isn't failed")
    _enqueue(session, company, message_id, user_id)


def queue_message(
    session: Session,
    company: CompanyContext,
    message_type: str,
    aggregate_type: str,
    aggregate_id: uuid.UUID,
    payload: dict[str, Any],
) -> uuid.UUID | None:
    """Any other message for BC (e.g. a payment hold), sent by the same worker job."""
    return _outbox(session, company, message_type, aggregate_type, aggregate_id, payload)


def today_in_india() -> date:
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).date()


def _dimensions(rows: list[Any]) -> dict[str, Any] | None:
    if not rows:
        return None
    first = rows[0]
    return {
        "location_code": first.location_code,
        "dimension_1_code": first.dimension_1_code,
        "dimension_2_code": first.dimension_2_code,
        "manual": first.source == "manual",
    }


def _due_date(invoice: Any) -> str | None:
    """MSME vendors: BC's due date is the 43B(h) pay-by date when that's earlier."""
    dates = [d for d in (invoice.due_date, invoice.msme_pay_by_date) if d is not None]
    return str(min(dates)) if dates else None


def _hold_changed_while_posting(
    session: Session, company: CompanyContext, invoice_id: uuid.UUID, sent_with_hold: bool
) -> None:
    """A hold put on (or lifted) while the invoice was on its way to BC: send it now."""
    row = session.execute(
        text(q.INVOICE_FOR_POSTING), {"invoice_id": invoice_id, "company_id": company.company_id}
    ).one()
    if bool(row.payment_hold) != sent_with_hold and row.erp_posted_document_no:
        from app.services import payment_hold  # (payment_hold imports this module)

        payment_hold.send_to_bc(
            session, company, invoice_id, row.erp_posted_document_no, hold=bool(row.payment_hold)
        )


def _outbox(
    session: Session,
    company: CompanyContext,
    message_type: str,
    aggregate_type: str,
    aggregate_id: uuid.UUID,
    payload: dict[str, Any],
) -> uuid.UUID | None:
    message_id = session.execute(
        text(q.INSERT_OUTBOX),
        {
            "company_id": company.company_id,
            "message_type": message_type,
            "aggregate_type": aggregate_type,
            "aggregate_id": aggregate_id,
            "payload": json.dumps(payload, default=str),
            "key": payload["idempotency_key"],
        },
    ).scalar()
    if message_id is None:
        return None  # already queued earlier
    _enqueue(session, company, uuid.UUID(str(message_id)), None)
    return uuid.UUID(str(message_id))


def _enqueue(
    session: Session, company: CompanyContext, message_id: uuid.UUID, user_id: uuid.UUID | None
) -> None:
    queue.enqueue(
        session,
        "outbox.send",
        {"message_id": str(message_id)},
        company_id=company.company_id,
        created_by=user_id,
        dedupe_key=f"outbox.send:{message_id}",
        max_attempts=MAX_ATTEMPTS,
    )


def _invoice_of_note(session: Session, debit_note_id: uuid.UUID) -> uuid.UUID:
    row = session.execute(
        text("SELECT invoice_id FROM pay.debit_note WHERE id = :d"), {"d": debit_note_id}
    ).one()
    return uuid.UUID(str(row.invoice_id))
