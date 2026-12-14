"""MSME payment deadlines (MSMED Act section 15, Income Tax Act section 43B(h)).

Micro and small enterprises registered on Udyam (not traders) must be paid within 45 days of
accepting the goods if there's a written agreement, or 15 days if there isn't. A purchase
paid late can't be deducted for tax until the year it's actually paid, and interest is owed
to the vendor.

- Day of acceptance = the latest goods receipt matched to the invoice (else the invoice date).
- Pay-by = acceptance + the agreed payment terms, at most 45 days (15 without an agreement).
- Set when the invoice is ready for approval, and checked again every hour ("msme.check"),
  since the vendor's details and payments come from BC. BC's due date is the pay-by date.
- Due in 7 days or less and unpaid: an "msme_due" exception goes to the finance head (overdue
  = critical). It closes by itself when BC shows the invoice paid.
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext
from app.services.exceptions import service as exceptions
from app.services.exceptions import sql as eq
from app.services.msme import sql as q

WITH_AGREEMENT_MAX = 45
WITHOUT_AGREEMENT = 15
WARN_DAYS = 7


def covered(category: str | None, activity: str | None, udyam_no: str | None) -> bool:
    """Micro or small, registered on Udyam, and not a trader."""
    return category in ("micro", "small") and bool(udyam_no) and activity != "trading"


def allowed_days(written_agreement: bool, terms_days: int | None) -> int:
    if not written_agreement:
        return WITHOUT_AGREEMENT
    if terms_days is None or terms_days <= 0:
        return WITH_AGREEMENT_MAX
    return min(int(terms_days), WITH_AGREEMENT_MAX)


def pay_by(accepted_on: date, written_agreement: bool, terms_days: int | None) -> date:
    return accepted_on + timedelta(days=allowed_days(written_agreement, terms_days))


def set_pay_by(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> date | None:
    """Works out (or clears) the invoice's MSME pay-by date."""
    row = session.execute(
        text(q.FACTS), {"invoice_id": invoice_id, "company_id": company.company_id}
    ).first()
    if row is None:
        return None
    due = None
    if covered(row.msme_category, row.msme_activity, row.udyam_no):
        due = pay_by(
            row.accepted_on or row.invoice_date,
            bool(row.msme_written_agreement),
            row.payment_terms_days,
        )
    session.execute(text(q.SET_PAY_BY), {"pay_by": due, "invoice_id": invoice_id})
    return due


def check(session: Session, company: CompanyContext, today: date | None = None) -> dict[str, int]:
    """Hourly job: deadlines refreshed, warnings raised, paid ones closed."""
    today = today or date.today()
    refreshed = 0
    for row in session.execute(text(q.OPEN_INVOICES), {"company_id": company.company_id}).all():
        set_pay_by(session, company, row.id)
        refreshed += 1

    closed = 0
    for exc in session.execute(
        text(q.SETTLED_WITH_OPEN_EXCEPTION), {"company_id": company.company_id}
    ).all():
        reason = "paid in BC" if exc.payment_status == "paid" else "no longer an MSME deadline"
        exceptions._close(session, exc.id, "resolved", "auto_cleared", reason, None)
        session.execute(
            text(eq.INSERT_COMMENT),
            {"exception_id": exc.id, "user_id": None, "body": f"Closed automatically: {reason}."},
        )
        closed += 1

    raised = 0
    for inv in session.execute(
        text(q.LIST),
        {"company_id": company.company_id, "today": today, "include_paid": False},
    ).all():
        days = int(inv.days_left)
        if days > WARN_DAYS:
            continue
        severity = "critical" if days < 0 else "high"
        summary = _summary(inv, days)
        current = session.execute(
            text(q.OPEN_MSME_EXCEPTION), {"invoice_id": inv.invoice_id}
        ).first()
        if current is not None:
            session.execute(
                text(q.UPDATE_EXCEPTION),
                {"summary": summary, "severity": severity, "exception_id": current.id},
            )
            continue
        latest = session.execute(
            text(eq.LATEST_OF_TYPE), {"invoice_id": inv.invoice_id, "exception_type": "msme_due"}
        ).first()
        if latest is not None and latest.status == "waived" and not (days < 0 <= _days(latest)):
            continue  # finance decided on it (raised again only when it becomes overdue)
        exceptions.open_exception(
            session,
            company.company_id,
            inv.invoice_id,
            "msme_due",
            summary,
            source_table="invoice",
            source_id=inv.invoice_id,
            severity=severity,
        )
        raised += 1
    return {"refreshed": refreshed, "raised": raised, "closed": closed}


def overview(
    session: Session, company: CompanyContext, today: date | None = None
) -> dict[str, Any]:
    today = today or date.today()
    rows = [
        _row(r)
        for r in session.execute(
            text(q.LIST), {"company_id": company.company_id, "today": today, "include_paid": True}
        )
    ]
    unpaid = [r for r in rows if r["payment_status"] != "paid"]
    for r in rows:
        r["bucket"] = (
            "paid"
            if r["payment_status"] == "paid"
            else "overdue"
            if r["days_left"] < 0
            else "due_soon"
            if r["days_left"] <= WARN_DAYS
            else "ok"
        )
        r["allowed_days"] = allowed_days(bool(r["msme_written_agreement"]), r["payment_terms_days"])
    overdue = [r for r in unpaid if r["days_left"] < 0]
    soon = [r for r in unpaid if 0 <= r["days_left"] <= WARN_DAYS]
    fy_end = date(today.year if today.month <= 3 else today.year + 1, 3, 31)
    return {
        "today": today,
        "rows": rows,
        "vendors": [
            _row(v)
            | {
                "covered": covered(v.msme_category, v.msme_activity, v.udyam_no),
                "allowed_days": allowed_days(bool(v.msme_written_agreement), v.payment_terms_days),
            }
            for v in session.execute(text(q.VENDORS), {"company_id": company.company_id})
        ],
        "summary": {
            "unpaid_count": len(unpaid),
            "unpaid_amount": _sum(unpaid),
            "due_soon_count": len(soon),
            "due_soon_amount": _sum(soon),
            "overdue_count": len(overdue),
            "overdue_amount": _sum(overdue),
            # Paid late, a purchase is still deductible in the year it's paid; unpaid at the
            # year end, the deduction moves to a later year.
            "deduction_delayed_if_unpaid_by": fy_end,
        },
    }


def _summary(inv: Any, days: int) -> str:
    when = (
        f"overdue by {-days} day{'s' if days != -1 else ''}"
        if days < 0
        else "due today"
        if days == 0
        else f"due in {days} day{'s' if days != 1 else ''}"
    )
    return (
        f"MSME payment {when} (pay by {inv.msme_pay_by_date:%d-%m-%Y}): "
        f"Rs {inv.outstanding} to {inv.vendor_name} ({inv.msme_category}). "
        "Paying late delays the tax deduction (section 43B(h)) and costs interest."
    )


def _days(exc: Any) -> int:
    """Days left when an exception was raised, read back from its summary (overdue = < 0)."""
    return -1 if "overdue" in (exc.summary or "") else 0


def _sum(rows: list[dict[str, Any]]) -> Decimal:
    return sum((Decimal(r["outstanding"]) for r in rows), Decimal(0))


def _row(row: Any) -> dict[str, Any]:
    return dict(row._mapping) if hasattr(row, "_mapping") else dict(vars(row))
