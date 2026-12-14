"""Payment hold: stops an invoice from being paid in BC.

On an invoice not yet posted, the hold goes to BC with the posting. On a posted invoice a
"set_payment_hold" / "release_payment_hold" message goes through the outbox (BC's "On Hold"
on the vendor ledger entry). Nothing is held automatically by A8: the tax team decides.
"""

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext
from app.services.approvals import posting

INVOICE = """
SELECT id, status, payment_hold, payment_hold_reason, erp_posted_document_no, payment_status
FROM pay.invoice WHERE id = :invoice_id AND company_id = :company_id
"""

SET = """
UPDATE pay.invoice SET payment_hold = :hold, payment_hold_reason = :reason, updated_at = now()
WHERE id = :invoice_id
"""


def set_hold(
    session: Session,
    company: CompanyContext,
    invoice_id: uuid.UUID,
    reason: str,
) -> str:
    inv = _invoice(session, company, invoice_id)
    if inv.payment_status == "paid":
        raise ValueError("The invoice is already paid: nothing to hold")
    if inv.payment_hold:
        return "already on hold"
    session.execute(text(SET), {"hold": True, "reason": reason[:500], "invoice_id": invoice_id})
    if inv.status == "posted" and inv.erp_posted_document_no:
        send_to_bc(session, company, invoice_id, inv.erp_posted_document_no, hold=True)
        return "on hold (sent to BC)"
    return "on hold (goes to BC with the posting)"


def release(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> str:
    inv = _invoice(session, company, invoice_id)
    if not inv.payment_hold:
        return "not on hold"
    session.execute(text(SET), {"hold": False, "reason": None, "invoice_id": invoice_id})
    if inv.status == "posted" and inv.erp_posted_document_no:
        send_to_bc(session, company, invoice_id, inv.erp_posted_document_no, hold=False)
        return "released (sent to BC)"
    return "released"


def send_to_bc(
    session: Session, company: CompanyContext, invoice_id: uuid.UUID, posted_no: str, *, hold: bool
) -> None:
    message_type = "set_payment_hold" if hold else "release_payment_hold"
    posting.queue_message(
        session,
        company,
        message_type,
        "invoice",
        invoice_id,
        {
            "idempotency_key": f"{message_type}:{invoice_id}:{uuid.uuid4()}",
            "posted_no": posted_no,
            "hold": hold,
        },
    )


def _invoice(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> Any:
    row = session.execute(
        text(INVOICE), {"invoice_id": invoice_id, "company_id": company.company_id}
    ).first()
    if row is None:
        raise LookupError("Invoice not found")
    return row
