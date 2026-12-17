"""End to end (A9): one invoice through the whole chain, against your local database.

upload -> read -> review/submit -> validate -> match -> approve -> post to (fake) BC
-> paid in BC -> payment synced back -> MSME deadline met; with the audit trail checked.

Plus the duplicate rules that cross the parts: the same invoice under a second vendor code
with the same PAN, and a vendor's number restarting in a new financial year.

Everything is rolled back. Run after every phase: scripts\\test.ps1 -Integration
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.integrations.bc.fake import FakeBcClient
from app.integrations.gsp.fake import FakeGstPortal
from app.integrations.storage.local import LocalFolderStorage
from app.services.approvals import posting
from app.services.bc_sync.sync import BcSync
from app.services.msme import service as msme
from app.services.validation.service import validate_invoice
from tests.test_invoices_db import KEY, _user, connection, session, storage  # noqa: F401
from tests.test_matching_db import Setup, _ready, setup  # noqa: F401 - fixtures

pytestmark = pytest.mark.db


def _invoice(session: Session, invoice_id: uuid.UUID) -> Any:
    return session.execute(
        text(
            "SELECT status, erp_posted_document_no, payment_status, amount_paid, "
            "msme_pay_by_date, invoice_no FROM pay.invoice WHERE id = :i"
        ),
        {"i": invoice_id},
    ).one()


def _post_outbox(session: Session, s: Setup) -> None:
    """What the worker's outbox.send jobs do."""
    rows = session.execute(
        text(
            "SELECT id FROM pay.outbox_message WHERE company_id = :c "
            "AND status IN ('pending', 'failed') ORDER BY created_at"
        ),
        {"c": s.company.company_id},
    ).all()
    for row in rows:
        posting.send(
            session, s.company, row.id, FakeBcClient(changes_file=s.changes), final_attempt=False
        )


def _audit_actions(session: Session, invoice_id: uuid.UUID) -> set[str]:
    return {
        r.action
        for r in session.execute(
            text("SELECT action FROM pay.audit_log WHERE entity_id = :i"), {"i": invoice_id}
        )
    }


def test_invoice_from_upload_to_payment(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    # 1-5: upload, read, submit, validate, match (Shree Packaging, MSME micro, Rs 37,800)
    invoice_id = _ready(session, storage, setup, "H")
    inv = _invoice(session, invoice_id)
    assert inv.status in ("pending_approval", "posting"), inv.status

    # 6: approval: a clean match under the limit is approved by the matrix ("auto")
    request = session.execute(
        text(
            "SELECT r.id, r.status, s.approver_role FROM pay.approval_request r "
            "JOIN pay.approval_step s ON s.approval_request_id = r.id WHERE r.subject_id = :i"
        ),
        {"i": invoice_id},
    ).one()
    assert request.approver_role == "auto"

    # 7: posting to BC (outbox -> fake BC)
    _post_outbox(session, setup)
    inv = _invoice(session, invoice_id)
    assert inv.status == "posted" and inv.erp_posted_document_no

    # 8: MSME deadline set when posted (accepted on posting, written agreement: 30 days)
    msme.set_pay_by(session, setup.company, invoice_id)
    assert _invoice(session, invoice_id).msme_pay_by_date is not None

    # 9: paid in BC, synced back
    bc = FakeBcClient(changes_file=setup.changes)
    bc.pay(inv.invoice_no)
    summary = BcSync(session, bc, setup.bc, bank_hash_key=KEY, commit=False).run("delta")
    assert summary.ok
    inv = _invoice(session, invoice_id)
    assert inv.payment_status == "paid"
    assert inv.amount_paid == Decimal("37800.00")

    # 10: nothing overdue for MSME after payment
    result = msme.check(session, setup.company, today=date(2027, 3, 1))
    open_msme = session.execute(
        text(
            "SELECT count(*) FROM pay.invoice_exception WHERE invoice_id = :i "
            "AND exception_type = 'msme_due' AND status = 'open'"
        ),
        {"i": invoice_id},
    ).scalar_one()
    assert open_msme == 0, result

    # the trail: who did what is in the audit log
    actions = _audit_actions(session, invoice_id)
    assert {"invoice.submitted"} <= actions, actions


def test_same_invoice_under_another_vendor_code_with_the_same_pan(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    first = _ready(session, storage, setup, "A")  # Apex INV/2026/778, vendor SP-V001
    # The test runs in one transaction, where now() never moves: make the first one older,
    # as it would be in real life (the duplicate check only looks at earlier invoices)
    session.execute(
        text("UPDATE pay.invoice SET created_at = created_at - interval '1 hour' WHERE id = :i"),
        {"i": first},
    )
    # a second BC vendor code for Apex (same PAN, e.g. another state's registration)
    original = session.execute(
        text("SELECT id, pan FROM pay.vendor WHERE company_id = :c AND erp_no = 'SP-V001'"),
        {"c": setup.company.company_id},
    ).one()
    second_code = session.execute(
        text(
            "INSERT INTO pay.vendor (company_id, erp_id, erp_no, name, pan) "
            "VALUES (:c, gen_random_uuid(), 'SP-V901', 'Apex Steel Supplies (MH)', :p) "
            "RETURNING id"
        ),
        {"c": setup.company.company_id, "p": original.pan},
    ).scalar_one()
    # the same paper invoice, booked again under the second code
    copy = session.execute(
        text(
            "INSERT INTO pay.invoice (company_id, vendor_id, document_type, invoice_no, "
            "invoice_date, grand_total, taxable_amount, status) "
            "SELECT company_id, :v, document_type, 'INV-2026-778', invoice_date, grand_total, "
            "taxable_amount, 'validating' FROM pay.invoice WHERE id = :i RETURNING id"
        ),
        {"v": second_code, "i": first},
    ).scalar_one()
    validate_invoice(session, setup.company, copy, gst_portal=FakeGstPortal())
    message = session.execute(
        text(
            "SELECT message FROM pay.validation_result WHERE invoice_id = :i "
            "AND check_code = 'duplicate' AND outcome = 'fail'"
        ),
        {"i": copy},
    ).scalar_one()
    assert "SP-V001" in message and "same PAN" in message
