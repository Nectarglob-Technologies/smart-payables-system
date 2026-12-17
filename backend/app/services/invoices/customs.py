"""Bill of Entry for imported goods (B4).

A foreign supplier's invoice carries no Indian GST. The IGST on imported goods is paid to
customs on the Bill of Entry, together with the customs duty; the GST credit is claimed from
the Bill of Entry, not from the invoice. The customs duty adds to the cost of the goods (an
item charge when posting in B6). One Bill of Entry per import invoice.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CurrentUser
from app.services import audit
from app.services.exceptions import service as exceptions
from app.services.invoices import normalize as n

EDIT_ROLES = ("ap_clerk", "ap_manager", "tax")
OPEN = ("needs_review", "validating", "exception", "pending_approval")

GET = """
SELECT b.*, u.display_name AS created_by_name
FROM pay.bill_of_entry b LEFT JOIN pay.app_user u ON u.id = b.created_by
WHERE b.invoice_id = :invoice_id
"""
INVOICE = "SELECT id, status FROM pay.invoice WHERE id = :invoice_id AND company_id = :company_id"
UPSERT = """
INSERT INTO pay.bill_of_entry
    (company_id, invoice_id, boe_no, boe_date, port_code, assessable_value, basic_customs_duty,
     social_welfare_surcharge, igst_paid, created_by)
VALUES (:company_id, :invoice_id, :boe_no, :boe_date, :port_code, :assessable_value,
        :basic_customs_duty, :social_welfare_surcharge, :igst_paid, :user_id)
ON CONFLICT (invoice_id) DO UPDATE SET
    boe_no = EXCLUDED.boe_no, boe_date = EXCLUDED.boe_date, port_code = EXCLUDED.port_code,
    assessable_value = EXCLUDED.assessable_value,
    basic_customs_duty = EXCLUDED.basic_customs_duty,
    social_welfare_surcharge = EXCLUDED.social_welfare_surcharge,
    igst_paid = EXCLUDED.igst_paid, updated_at = now()
RETURNING id
"""
SAME_NUMBER = """
SELECT invoice_id FROM pay.bill_of_entry
WHERE company_id = :company_id AND boe_no = :boe_no AND boe_date = :boe_date
  AND invoice_id <> :invoice_id
"""
MONEY = ("assessable_value", "basic_customs_duty", "social_welfare_surcharge", "igst_paid")


class CustomsError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def get(session: Session, user: CurrentUser, invoice_id: uuid.UUID) -> dict[str, Any] | None:
    _invoice(session, user, invoice_id)
    row = session.execute(text(GET), {"invoice_id": invoice_id}).first()
    if row is None:
        return None
    return dict(row._mapping) if hasattr(row, "_mapping") else dict(vars(row))


def save(
    session: Session, user: CurrentUser, invoice_id: uuid.UUID, values: dict[str, Any]
) -> dict[str, Any]:
    if not user.has_any_role(*EDIT_ROLES):
        raise CustomsError(403, "Only AP and Tax can enter the Bill of Entry")
    invoice = _invoice(session, user, invoice_id)
    if invoice.status not in OPEN:
        raise CustomsError(409, f"Invoice is '{invoice.status}': the Bill of Entry is fixed")
    boe_no = n.clean(values.get("boe_no"))
    boe_date = values.get("boe_date")
    if isinstance(boe_date, str):
        boe_date = n.parse_date(boe_date)
    if not boe_no or not isinstance(boe_date, date):
        raise CustomsError(422, "Bill of Entry number and date are required")
    amounts = {}
    for key in MONEY:
        raw = values.get(key)
        amount = n.parse_money(str(raw)) if raw not in (None, "") else Decimal(0)
        if amount is None or amount < 0:
            raise CustomsError(422, f"{key.replace('_', ' ')}: not an amount")
        amounts[key] = amount
    other = session.execute(
        text(SAME_NUMBER),
        {"company_id": user.company.company_id, "boe_no": boe_no, "boe_date": boe_date,
         "invoice_id": invoice_id},
    ).first()  # fmt: skip
    if other is not None:
        raise CustomsError(409, f"Bill of Entry {boe_no} is already linked to another invoice")
    session.execute(
        text(UPSERT),
        {"company_id": user.company.company_id, "invoice_id": invoice_id, "boe_no": boe_no,
         "boe_date": boe_date, "port_code": n.clean_code(values.get("port_code")),
         "user_id": user.id, **amounts},
    )  # fmt: skip
    audit.record(
        session,
        audit.actor_for(user),
        "invoice.bill_of_entry",
        "invoice",
        invoice_id,
        after={"boe_no": boe_no, "boe_date": boe_date.isoformat(),
               **{k: str(v) for k, v in amounts.items()}},
    )  # fmt: skip
    if invoice.status in ("validating", "exception"):
        exceptions.enqueue_validation(session, user.company, invoice_id, user.id)
    return get(session, user, invoice_id) or {}


def _invoice(session: Session, user: CurrentUser, invoice_id: uuid.UUID) -> Any:
    row = session.execute(
        text(INVOICE), {"invoice_id": invoice_id, "company_id": user.company.company_id}
    ).first()
    if row is None:
        raise CustomsError(404, "Invoice not found")
    return row
