"""GSTR-2B download and ITC reconciliation (Tax tab "ITC").

1. The GSTR-2B of one of our GSTINs for a month is fetched from the GST portal (fake for now)
   and saved; fetching again replaces it.
2. Our invoices billed to that GSTIN are compared with it (reconcile.py).
3. ITC at risk on an invoice opens an "itc_risk" exception for the tax team (Neha). Nothing is
   put on payment hold automatically: she decides (follow up, hold payment, accept the 2B
   values, not eligible ...). When a later 2B fixes it, the exception closes by itself and a
   hold she put on for ITC is lifted.
4. A vendor credit note in the 2B for one of our debit notes marks the debit note
   "vendor credit note received".

The 2B for a month is generated on the 14th of the next month; a job fetches last month's
2B every day from the 15th until it has it.
"""

import json
import uuid
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext, CurrentUser
from app.integrations.gsp.base import Gstr2bReturn, Gstr2bSource
from app.services import audit, payment_hold
from app.services.exceptions import service as exceptions
from app.services.exceptions import sql as eq
from app.services.itc import reconcile as rc
from app.services.itc import sql as q
from app.services.validation.checks import _fold

HOLD_PREFIX = "ITC: "
# Decisions that settle the exception (the others keep it open).
SETTLING = {"accept_2b", "not_eligible", "linked", "reject_in_ims"}
DECISION_TEXT = {
    "follow_up": "Following up with the vendor",
    "accept_2b": "Accepted the 2B values",
    "not_eligible": "ITC not claimed (not eligible)",
    "linked": "Linked to our invoice / same vendor",
    "reject_in_ims": "To be rejected in IMS",
    "hold_payment": "Payment put on hold until the vendor fixes it",
}
STATUS_TEXT = {
    "amount_mismatch": "The vendor reported different amounts in GSTR-1",
    "gstin_mismatch": "The vendor reported it under another GSTIN",
    "missing_in_2b": "Not in our GSTR-2B: the vendor hasn't filed it",
    "itc_unavailable": "In the 2B, but the portal says ITC isn't available",
}


class ItcError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


def period_bounds(period: str) -> tuple[date, date]:
    if len(period) != 6 or not period.isdigit() or not 1 <= int(period[4:]) <= 12:
        raise ItcError(422, "Period must be YYYYMM, e.g. 202611")
    year, month = int(period[:4]), int(period[4:])
    end = date(year + month // 12, month % 12 + 1, 1)
    return date(year, month, 1), end


def previous_period(today: date) -> str:
    year, month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    return f"{year}{month:02d}"


# ------------------------------------------------------------------ fetch + reconcile


def fetch_and_reconcile(
    session: Session,
    company: CompanyContext,
    registration_id: uuid.UUID,
    period: str,
    source: Gstr2bSource,
    *,
    user_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    period_bounds(period)
    reg = session.execute(
        text(q.REGISTRATION),
        {"registration_id": registration_id, "company_id": company.company_id},
    ).first()
    if reg is None:
        raise ItcError(404, "GST registration not found")
    portal = source.gstr2b(str(reg.gstin), period)
    return_id = save_return(session, reg.id, portal)
    summary = reconcile_period(session, company, reg.id, period, return_id)
    actor = audit.Actor("user", user_id, company) if user_id else audit.system_actor(company, "job")
    audit.record(
        session,
        actor,
        "gstr2b.reconciled",
        "gstr2b_return",
        return_id,
        after={"gstin": reg.gstin, "period": period, **summary},
    )
    return {"gstin": str(reg.gstin), "period": period, **summary}


def save_return(session: Session, registration_id: uuid.UUID, portal: Gstr2bReturn) -> uuid.UUID:
    return_id = uuid.UUID(
        str(
            session.execute(
                text(q.UPSERT_RETURN),
                {
                    "registration_id": registration_id,
                    "period": portal.period,
                    "generated_on": portal.generated_on,
                    "source": "gsp",
                    "entry_count": len(portal.entries),
                },
            ).scalar_one()
        )
    )
    session.execute(text(q.DETACH_OLD_ENTRIES), {"return_id": return_id})
    session.execute(text(q.DELETE_OLD_ENTRY_RESULTS), {"return_id": return_id})
    session.execute(text(q.DELETE_ENTRIES), {"return_id": return_id})
    for e in portal.entries:
        session.execute(
            text(q.INSERT_ENTRY),
            {
                "return_id": return_id,
                "section": e.section,
                "supplier_gstin": e.supplier_gstin,
                "supplier_name": e.supplier_name,
                "document_type": e.document_type,
                "document_no": e.document_no,
                "document_date": e.document_date,
                "place_of_supply": e.place_of_supply,
                "reverse_charge": e.reverse_charge,
                "taxable": e.taxable_amount,
                "igst": e.igst_amount,
                "cgst": e.cgst_amount,
                "sgst": e.sgst_amount,
                "cess": e.cess_amount,
                "itc_available": e.itc_available,
                "itc_unavailable_reason": e.itc_unavailable_reason,
                "supplier_filing_date": e.supplier_filing_date,
            },
        )
    return return_id


def reconcile_period(
    session: Session,
    company: CompanyContext,
    registration_id: uuid.UUID,
    period: str,
    return_id: uuid.UUID,
) -> dict[str, Any]:
    start, end = period_bounds(period)
    books = [
        rc.BookInvoice(
            r.id, r.vendor_gstin, r.invoice_no, r.invoice_date, Decimal(r.taxable), Decimal(r.tax)
        )
        for r in session.execute(
            text(q.BOOKS),
            {
                "company_id": company.company_id,
                "registration_id": registration_id,
                "start": start,
                "end": end,
                "period": period,
            },
        )
    ]
    unchecked = [
        rc.BookInvoice(
            r.id, r.vendor_gstin, r.invoice_no, r.invoice_date, Decimal(r.taxable), Decimal(r.tax)
        )
        for r in session.execute(
            text(q.BOOKS_UNCHECKED),
            {"company_id": company.company_id, "registration_id": registration_id, "start": start},
        )
    ]
    entries = session.execute(
        text("SELECT * FROM pay.gstr2b_entry WHERE gstr2b_return_id = :r"), {"r": return_id}
    ).all()
    invoices_in_2b = [
        rc.PortalEntry(
            e.id,
            e.supplier_gstin,
            e.document_no,
            e.document_date,
            Decimal(e.taxable_amount),
            _tax(e),
            e.itc_available,
            e.itc_unavailable_reason,
        )
        for e in entries
        if e.document_type in ("invoice", "debit_note")
    ]
    unchecked_ids = {u.id for u in unchecked}
    results = [
        r
        for r in rc.reconcile([*books, *unchecked], invoices_in_2b)
        if not (
            r.status == "missing_in_2b" and r.invoice is not None and r.invoice.id in unchecked_ids
        )
    ]
    books += [r.invoice for r in results if r.invoice is not None and r.invoice.id in unchecked_ids]

    params = {
        "company_id": company.company_id,
        "period": period,
        "registration_id": str(registration_id),
        "invoice_ids": [str(b.id) for b in books],
    }
    previous = session.execute(text(q.PREVIOUS), params).all()
    by_invoice = {str(p.invoice_id): p for p in previous if p.invoice_id}
    by_key = {p.key: p for p in previous if p.invoice_id is None and p.key}
    session.execute(text(q.RETIRE), params)

    counts: dict[str, int] = {}
    at_risk = Decimal(0)
    actor = audit.system_actor(company, "job")
    for res in results:
        details = dict(res.details)
        details["registration_id"] = str(registration_id)
        if res.entry is not None:
            details["key"] = "|".join(
                str(k)
                for k in rc.key(
                    res.entry.supplier_gstin, res.entry.document_no, res.entry.document_date
                )
            )
        if res.invoice is not None and res.invoice.invoice_date < start:
            details["invoice_month"] = f"{res.invoice.invoice_date:%Y%m}"  # filed late / still
        if res.status == "missing_in_books" and res.entry is not None:
            details |= _who_is_it(session, company, res.entry)
        prev = (
            by_invoice.get(str(res.invoice.id))
            if res.invoice is not None
            else by_key.get(details.get("key"))
        )
        carried = prev if prev is not None and prev.status == res.status else None
        recon_id = _insert(session, company, period, res, details, carried)
        counts[res.status] = counts.get(res.status, 0) + 1
        if res.invoice is None:
            continue
        decision = carried.decision if carried else None
        session.execute(
            text(q.SET_ITC_STATUS),
            {"itc_status": rc.itc_status(res.status, decision), "invoice_id": res.invoice.id},
        )
        if res.status in rc.AT_RISK and decision not in SETTLING:
            at_risk += risk_amount(res.status, res.tax_difference, res.invoice.tax)
            _raise_exception(session, company, res, recon_id, period)
        else:
            _clear_exception(session, company, res.invoice.id, recon_id, res.status, actor)

    credit_notes = _credit_notes(session, company, period, registration_id, entries)
    session.execute(text(q.RETURN_STATUS), {"status": "reconciled", "return_id": return_id})
    return {
        "invoices_checked": len(books),
        "entries_in_2b": len(entries),
        "counts": counts,
        "itc_at_risk": at_risk,
        "credit_notes_linked": credit_notes,
    }


def _insert(
    session: Session,
    company: CompanyContext,
    period: str,
    res: rc.Result,
    details: dict[str, Any],
    carried: Any,
) -> uuid.UUID:
    return uuid.UUID(
        str(
            session.execute(
                text(q.INSERT_RESULT),
                {
                    "company_id": company.company_id,
                    "period": period,
                    "invoice_id": res.invoice.id if res.invoice else None,
                    "entry_id": res.entry.id if res.entry else None,
                    "status": res.status,
                    "tax_difference": res.tax_difference,
                    "details": json.dumps(details, default=str),
                    "ims_suggestion": res.ims_suggestion,
                    "decision": carried.decision if carried else None,
                    "decision_note": carried.decision_note if carried else None,
                    "decided_by": carried.decided_by if carried else None,
                    "decided_at": carried.decided_at if carried else None,
                },
            ).scalar_one()
        )
    )


def _raise_exception(
    session: Session, company: CompanyContext, res: rc.Result, recon_id: uuid.UUID, period: str
) -> None:
    if res.invoice is None:
        return
    summary = (
        f"ITC at risk ({period[4:]}/{period[:4]} GSTR-2B): {STATUS_TEXT[res.status]}. "
        f"Our tax Rs {res.invoice.tax}, difference Rs {res.tax_difference}."
    )
    current = session.execute(text(q.OPEN_ITC_EXCEPTION), {"invoice_id": res.invoice.id}).first()
    if current is not None:
        session.execute(
            text(q.POINT_EXCEPTION),
            {"recon_id": recon_id, "summary": summary, "exception_id": current.id},
        )
        return
    latest = session.execute(
        text(eq.LATEST_OF_TYPE), {"invoice_id": res.invoice.id, "exception_type": "itc_risk"}
    ).first()
    if (
        latest is not None
        and latest.status == "waived"
        and (latest.resolution_code or "").startswith("itc_")
    ):
        return  # the tax team already decided on it
    exceptions.open_exception(
        session,
        company.company_id,
        res.invoice.id,
        "itc_risk",
        summary,
        source_table="itc_reconciliation",
        source_id=recon_id,
    )


def _clear_exception(
    session: Session,
    company: CompanyContext,
    invoice_id: Any,
    recon_id: uuid.UUID,
    status: str,
    actor: audit.Actor,
) -> None:
    """Fixed in a later 2B: the exception closes and an ITC hold is lifted."""
    current = session.execute(text(q.OPEN_ITC_EXCEPTION), {"invoice_id": invoice_id}).first()
    if current is not None:
        exceptions._close(
            session, current.id, "resolved", "auto_cleared", f"GSTR-2B now: {status}", None
        )
        session.execute(
            text(eq.INSERT_COMMENT),
            {
                "exception_id": current.id,
                "user_id": None,
                "body": f"Cleared automatically: the GSTR-2B now shows '{status}'.",
            },
        )
    if status in ("matched", "date_mismatch"):
        inv = session.execute(
            text("SELECT payment_hold, payment_hold_reason FROM pay.invoice WHERE id = :i"),
            {"i": invoice_id},
        ).one()
        if inv.payment_hold and (inv.payment_hold_reason or "").startswith(HOLD_PREFIX):
            payment_hold.release(session, company, uuid.UUID(str(invoice_id)))
            audit.record(
                session,
                actor,
                "invoice.payment_hold_released",
                "invoice",
                uuid.UUID(str(invoice_id)),
                after={"reason": "GSTR-2B now matches", "recon_id": recon_id},
            )


def _who_is_it(session: Session, company: CompanyContext, entry: rc.PortalEntry) -> dict[str, Any]:
    """In the 2B but not in our books: is it an invoice still being processed, or unknown?"""
    out: dict[str, Any] = {}
    vendor = session.execute(
        text(q.VENDOR_BY_GSTIN), {"company_id": company.company_id, "gstin": entry.supplier_gstin}
    ).first()
    if vendor is not None:
        out["vendor_id"] = str(vendor.id)
        out["vendor_name"] = vendor.name
    for inv in session.execute(
        text(q.OUR_INVOICES_FROM),
        {"company_id": company.company_id, "gstin": entry.supplier_gstin.upper()},
    ):
        if _fold(inv.invoice_no) == _fold(entry.document_no) and rc.fiscal_year(
            inv.invoice_date
        ) == rc.fiscal_year(entry.document_date):
            out["our_invoice"] = {
                "id": str(inv.id),
                "invoice_no": inv.invoice_no,
                "status": inv.status,
            }
            break
    return out


def _credit_notes(
    session: Session,
    company: CompanyContext,
    period: str,
    registration_id: uuid.UUID,
    entries: Sequence[Any],
) -> int:
    linked = 0
    for e in entries:
        if e.document_type != "credit_note":
            continue
        total = Decimal(e.taxable_amount) + _tax(e)
        note = session.execute(
            text(q.DEBIT_NOTE_FOR_CREDIT_NOTE),
            {
                "company_id": company.company_id,
                "gstin": e.supplier_gstin,
                "total": total,
                "document_no": e.document_no,
            },
        ).first()
        details: dict[str, Any] = {
            "registration_id": str(registration_id),
            "in_2b": {"taxable": str(e.taxable_amount), "tax": str(_tax(e))},
            "kind": "credit_note",
        }
        status = "missing_in_books"
        if note is not None:
            if note.status != "vendor_credit_note_received":
                session.execute(
                    text(q.CREDIT_NOTE_RECEIVED),
                    {
                        "document_no": e.document_no,
                        "document_date": e.document_date,
                        "debit_note_id": note.id,
                    },
                )
                audit.record(
                    session,
                    audit.system_actor(company, "job"),
                    "debit_note.vendor_credit_note_received",
                    "debit_note",
                    note.id,
                    after={"credit_note_no": e.document_no, "period": period},
                )
                linked += 1
            details["debit_note"] = {"id": str(note.id), "debit_note_no": note.debit_note_no}
            status = "matched"
        session.execute(
            text(q.INSERT_RESULT),
            {
                "company_id": company.company_id,
                "period": period,
                "invoice_id": None,
                "entry_id": e.id,
                "status": status,
                "tax_difference": Decimal(0),
                "details": json.dumps(details),
                "ims_suggestion": "accept" if note is not None else "pending",
                "decision": None,
                "decision_note": None,
                "decided_by": None,
                "decided_at": None,
            },
        )
    return linked


# ------------------------------------------------------------------ screens


def overview(session: Session, company: CompanyContext) -> dict[str, Any]:
    return {
        "registrations": [
            _row(r)
            for r in session.execute(text(q.REGISTRATIONS), {"company_id": company.company_id})
        ],
        "returns": [
            _row(r) for r in session.execute(text(q.PERIODS), {"company_id": company.company_id})
        ],
        "suggested_period": previous_period(date.today()),
    }


def list_results(
    session: Session, company: CompanyContext, registration_id: uuid.UUID, period: str
) -> dict[str, Any]:
    period_bounds(period)
    ret = session.execute(
        text(q.RETURN_FOR), {"registration_id": registration_id, "period": period}
    ).first()
    rows = [
        _row(r) | {"decisions": list(rc.DECISIONS.get(r.status, ()))}
        for r in session.execute(
            text(q.LIST),
            {
                "company_id": company.company_id,
                "period": period,
                "registration_id": str(registration_id),
            },
        )
    ]
    for r in rows:
        if r["details"] and r["details"].get("kind") == "credit_note":
            r["decisions"] = [] if r["status"] == "matched" else ["linked", "reject_in_ims"]
    summary: dict[str, Any] = {"counts": {}, "itc_in_2b": Decimal(0), "itc_at_risk": Decimal(0)}
    for r in rows:
        summary["counts"][r["status"]] = summary["counts"].get(r["status"], 0) + 1
        if r["entry_tax"] is not None and r["itc_available"]:
            summary["itc_in_2b"] += Decimal(r["entry_tax"])
        if r["status"] in rc.AT_RISK and r["decision"] not in SETTLING:
            summary["itc_at_risk"] += risk_amount(
                r["status"], Decimal(r["tax_difference"]), Decimal(r["our_tax"] or 0)
            )
    return {"return": _row(ret) if ret else None, "rows": rows, "summary": summary}


def for_invoice(session: Session, invoice_id: uuid.UUID) -> dict[str, Any] | None:
    row = session.execute(text(q.FOR_INVOICE), {"invoice_id": invoice_id}).first()
    return _row(row) if row else None


# ------------------------------------------------------------------ decisions


def decide(
    session: Session,
    user: CurrentUser,
    recon_id: uuid.UUID,
    decision: str,
    note: str | None,
) -> dict[str, Any]:
    if not user.has_any_role("tax"):
        raise ItcError(403, "Only the tax team decides on ITC")
    row = session.execute(
        text(q.GET), {"recon_id": recon_id, "company_id": user.company.company_id}
    ).first()
    if row is None or not row.is_current:
        raise ItcError(404, "Result not found (fetch the 2B again?)")
    allowed = rc.DECISIONS.get(row.status, ())
    if (row.details or {}).get("kind") == "credit_note":
        allowed = () if row.status == "matched" else ("linked", "reject_in_ims")
    if decision not in allowed:
        raise ItcError(409, f"'{decision}' isn't possible on '{row.status}'")
    if decision in ("not_eligible", "reject_in_ims", "linked", "accept_2b") and not (
        note and note.strip()
    ):
        raise ItcError(422, "Give a reason")
    if decision == "hold_payment" and row.invoice_id is None:
        raise ItcError(409, "No invoice of ours to hold")

    session.execute(
        text(q.DECIDE),
        {"decision": decision, "note": note, "user_id": user.id, "recon_id": recon_id},
    )
    message = DECISION_TEXT[decision]
    if row.invoice_id is not None:
        invoice_id = uuid.UUID(str(row.invoice_id))
        session.execute(
            text(q.SET_ITC_STATUS),
            {"itc_status": rc.itc_status(row.status, decision), "invoice_id": invoice_id},
        )
        if decision == "hold_payment":
            try:
                message = "Payment " + payment_hold.set_hold(
                    session,
                    user.company,
                    invoice_id,
                    f"{HOLD_PREFIX}{STATUS_TEXT.get(row.status, row.status)}",
                )
            except ValueError as error:
                raise ItcError(409, str(error)) from error
        _exception_after_decision(session, user, invoice_id, decision, note)
    audit.record(
        session,
        audit.actor_for(user),
        f"itc.{decision}",
        "itc_reconciliation",
        recon_id,
        after={"status": row.status, "invoice_id": row.invoice_id, "note": note},
    )
    return {"message": message}


def release_hold(session: Session, user: CurrentUser, invoice_id: uuid.UUID) -> dict[str, Any]:
    if not user.has_any_role("tax", "ap_manager"):
        raise ItcError(403, "Only the tax team or AP manager can release a payment hold")
    inv = session.execute(
        text("SELECT payment_hold_reason FROM pay.invoice WHERE id = :i AND company_id = :c"),
        {"i": invoice_id, "c": user.company.company_id},
    ).first()
    if inv is None:
        raise ItcError(404, "Invoice not found")
    if not (inv.payment_hold_reason or "").startswith(HOLD_PREFIX):
        raise ItcError(409, "This hold isn't an ITC hold (e.g. a bank change): decide it there")
    message = payment_hold.release(session, user.company, invoice_id)
    audit.record(
        session, audit.actor_for(user), "invoice.payment_hold_released", "invoice", invoice_id
    )
    return {"message": f"Payment hold {message}"}


def _exception_after_decision(
    session: Session, user: CurrentUser, invoice_id: uuid.UUID, decision: str, note: str | None
) -> None:
    exc = session.execute(text(q.OPEN_ITC_EXCEPTION), {"invoice_id": invoice_id}).first()
    if exc is None:
        return
    body = DECISION_TEXT[decision] + (f": {note.strip()}" if note and note.strip() else "")
    session.execute(
        text(eq.INSERT_COMMENT), {"exception_id": exc.id, "user_id": user.id, "body": body}
    )
    if decision in SETTLING:
        exceptions._close(session, exc.id, "waived", f"itc_{decision}", note, user.id)
    elif decision == "follow_up":
        session.execute(text(eq.WAIT), {"exception_id": exc.id, "user_id": user.id})


# ------------------------------------------------------------------ job


def auto_fetch(
    session: Session, company: CompanyContext, source: Gstr2bSource, today: date | None = None
) -> dict[str, Any]:
    """Daily job: from the 15th, fetch last month's 2B for each GSTIN that doesn't have it."""
    today = today or date.today()
    if today.day < 15:
        return {"skipped": "last month's GSTR-2B is generated on the 14th"}
    period = previous_period(today)
    done = []
    for reg in session.execute(
        text(q.ACTIVE_REGISTRATION_PERIODS), {"company_id": company.company_id, "period": period}
    ).all():
        done.append(fetch_and_reconcile(session, company, reg.id, period, source))
    return {"period": period, "fetched": len(done)}


def risk_amount(status: str, tax_difference: Decimal, our_tax: Decimal) -> Decimal:
    """ITC we may lose: all of it when it isn't in the 2B (or not available, or under another
    GSTIN); only the excess over the 2B on an amount mismatch."""
    if status in ("missing_in_2b", "itc_unavailable", "gstin_mismatch"):
        return our_tax
    if status == "amount_mismatch":
        return max(tax_difference, Decimal(0))
    return Decimal(0)


def _tax(e: Any) -> Decimal:
    return Decimal(e.igst_amount + e.cgst_amount + e.sgst_amount + e.cess_amount)


def _row(row: Any) -> dict[str, Any]:
    return dict(row._mapping) if hasattr(row, "_mapping") else dict(vars(row))
