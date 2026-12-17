"""Approvals, debit notes and posting against your local database (fake BC).

Uses the fixtures from test_matching_db.py; everything is rolled back at the end.
Run with: scripts\\test.ps1 -Integration
"""

import contextlib
import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.integrations.bc.fake import FakeBcClient
from app.integrations.gsp.fake import FakeGstPortal
from app.integrations.storage.local import LocalFolderStorage
from app.services.approvals import posting
from app.services.approvals import service as approvals
from app.services.exceptions import service as exceptions
from app.services.invoices import review
from app.services.matching.service import match_invoice
from app.services.validation.service import validate_invoice
from tests.test_invoices_db import _user, connection, session, storage  # noqa: F401 - fixtures
from tests.test_matching_db import Setup, _exception, _ready, setup  # noqa: F401 - fixtures

pytestmark = pytest.mark.db


def _status(session: Session, invoice_id: uuid.UUID) -> Any:
    return session.execute(
        text("SELECT status, erp_posted_document_no FROM pay.invoice WHERE id = :i"),
        {"i": invoice_id},
    ).one()


def _request(session: Session, subject_id: uuid.UUID) -> Any:
    return session.execute(
        text(
            "SELECT r.id, r.status, s.approver_role FROM pay.approval_request r "
            "JOIN pay.approval_step s ON s.approval_request_id = r.id "
            "WHERE r.subject_id = :i ORDER BY r.requested_at DESC LIMIT 1"
        ),
        {"i": subject_id},
    ).one()


def _send_postings(session: Session, s: Setup, final: bool = False) -> None:
    """What the worker's outbox.send jobs do."""
    for row in session.execute(
        text(
            "SELECT id FROM pay.outbox_message WHERE company_id = :c AND status IN ('pending', 'failed') ORDER BY created_at"
        ),
        {"c": s.company.company_id},
    ).all():
        with contextlib.suppress(Exception):  # the test checks what was recorded
            posting.send(
                session,
                s.company,
                row.id,
                FakeBcClient(changes_file=s.changes),
                final_attempt=final,
            )


def test_clean_small_invoice_is_approved_and_posted(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    invoice_id = _ready(session, storage, setup, "BC")  # clean, Rs 11,328
    assert _request(session, invoice_id).approver_role == "auto"
    assert _status(session, invoice_id).status == "posting"
    _send_postings(session, setup)
    status = _status(session, invoice_id)
    assert status.status == "posted" and status.erp_posted_document_no.startswith("PPI-")
    left = session.execute(
        text(
            "SELECT sum(g.qty_not_invoiced) FROM pay.goods_receipt_line g JOIN pay.goods_receipt r ON r.id = g.goods_receipt_id "
            "WHERE r.company_id = :c AND r.receipt_no IN ('GRN-611', 'GRN-612')"
        ),
        {"c": setup.company.company_id},
    ).scalar_one()
    assert left == 0  # our copy of BC's "invoiced" is updated straight away


def test_approver_and_four_eyes(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    invoice_id = _ready(session, storage, setup, "A")  # Rs 1,27,440
    request = _request(session, invoice_id)
    assert (request.status, request.approver_role) == ("pending", "approver")
    priya = _user(session, setup.company, "priya@example.com")
    with pytest.raises(approvals.ApprovalError) as wrong_role:
        approvals.decide(session, priya, request.id, "approve", None)
    assert wrong_role.value.status_code == 403
    admin = _user(session, setup.company, "admin@example.com")  # passes roles, but...
    session.execute(
        text(
            "INSERT INTO pay.audit_log (company_id, actor_type, actor_user_id, action, entity_type, entity_id) "
            "VALUES (:c, 'user', :u, 'invoice.field_corrected', 'invoice', :i)"
        ),
        {"c": setup.company.company_id, "u": admin.id, "i": invoice_id},
    )
    with pytest.raises(approvals.ApprovalError, match="someone else"):
        approvals.decide(session, admin, request.id, "approve", None)
    suresh = _user(session, setup.company, "suresh@example.com")
    with pytest.raises(approvals.ApprovalError) as no_reason:
        approvals.decide(session, suresh, request.id, "reject", " ")
    assert no_reason.value.status_code == 422
    approvals.decide(session, suresh, request.id, "approve", "OK")
    assert _status(session, invoice_id).status == "posting"


def test_large_invoice_goes_to_the_finance_head(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    invoice_id = _ready(session, storage, setup, "X-BIG")  # Rs 10,97,400
    request = _request(session, invoice_id)
    assert request.approver_role == "finance_head"
    with pytest.raises(approvals.ApprovalError):
        approvals.decide(
            session,
            _user(session, setup.company, "suresh@example.com"),
            request.id,
            "approve",
            None,
        )
    approvals.decide(
        session, _user(session, setup.company, "meera@example.com"), request.id, "approve", None
    )
    _send_postings(session, setup)
    assert _status(session, invoice_id).status == "posted"


def test_debit_note_approval_and_credit_memo(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    invoice_id = _ready(session, storage, setup, "F")
    anita = _user(session, setup.company, "anita@example.com")
    exceptions.decide_variance(
        session, anita, _exception(session, invoice_id, "price_variance"), "debit_note", None
    )
    # what the worker does next: check again, match again (Ready for approval + debit note)
    validate_invoice(session, setup.company, invoice_id, gst_portal=FakeGstPortal())
    match_invoice(session, setup.company, invoice_id)
    note = session.execute(
        text(
            "SELECT id, debit_note_no, total_amount, created_by FROM pay.debit_note WHERE invoice_id = :i"
        ),
        {"i": invoice_id},
    ).one()
    assert note.total_amount == Decimal("590.00") and note.debit_note_no.startswith("DN/")
    assert note.created_by == anita.id
    note_request = _request(session, note.id)
    assert note_request.approver_role == "ap_manager"
    invoice_request = _request(session, invoice_id)
    assert invoice_request.approver_role == "approver"  # not clean: a difference was decided

    approvals.decide(
        session,
        _user(session, setup.company, "suresh@example.com"),
        invoice_request.id,
        "approve",
        None,
    )
    approvals.decide(
        session,
        _user(session, setup.company, "kavita@example.com"),
        note_request.id,
        "approve",
        None,
    )
    _send_postings(session, setup)  # the invoice first...
    _send_postings(session, setup)  # ...then the credit memo it queued
    posted = session.execute(
        text("SELECT status, erp_credit_memo_no FROM pay.debit_note WHERE id = :d"), {"d": note.id}
    ).one()
    assert posted.status == "posted" and posted.erp_credit_memo_no.startswith("PPCM-")
    invoice = session.execute(
        text("SELECT * FROM pay.invoice WHERE id = :i"), {"i": invoice_id}
    ).one()
    assert approvals.invoice_view(session, invoice)["net_payable"] == Decimal("14160.00")


def test_failed_posting_goes_to_the_ap_manager(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    FakeBcClient(changes_file=setup.changes).fail_next_postings(1)
    invoice_id = _ready(session, storage, setup, "H")  # auto-approved
    _send_postings(session, setup, final=True)
    failed = _exception(session, invoice_id, "posting_failed")
    kavita = _user(session, setup.company, "kavita@example.com")
    exceptions.retry_posting(session, kavita, failed, "BC fixed")
    _send_postings(session, setup)
    assert _status(session, invoice_id).status == "posted"


def test_send_back_cancels_the_approval(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    invoice_id = _ready(session, storage, setup, "A")
    request = _request(session, invoice_id)
    approvals.decide(
        session,
        _user(session, setup.company, "suresh@example.com"),
        request.id,
        "send_back",
        "Check the plates",
    )
    assert _status(session, invoice_id).status == "needs_review"
    assert _request(session, invoice_id).status == "cancelled"
    review.submit(session, _user(session, setup.company, "priya@example.com"), invoice_id)


# ------------------------------------------------------------------ B6a


class CreateOnlyBc:
    """Like a real BC with ERP_POST_MODE=create: the purchase invoice is only created."""

    def __init__(self) -> None:
        self.payloads: list[dict[str, Any]] = []

    def post_purchase_invoice(self, payload: dict[str, Any]) -> Any:
        from app.integrations.erp.base import PostedDocument

        self.payloads.append(payload)
        return PostedDocument("PI-0042", "", posted=False)


def test_created_in_bc_then_posted_there(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    invoice_id = _ready(session, storage, setup, "BC")  # clean, Rs 11,328, CGST + SGST 1,728
    bc = CreateOnlyBc()
    message = session.execute(
        text("SELECT id FROM pay.outbox_message WHERE aggregate_id = :i"), {"i": invoice_id}
    ).scalar_one()
    posting.send(session, setup.company, message, bc, final_attempt=True)  # type: ignore[arg-type]
    sent = bc.payloads[0]
    assert sent["location_code"] == "PUNE" and sent["posting_date"]
    assert sent["lines"][0]["dimensions"]["location_code"] == "PUNE"
    assert _status(session, invoice_id).status == "in_erp"

    # an accountant posts it in BC; BC worked out Rs 1,800 of GST (a wrong GST group): the
    # next sync finishes the invoice and Tax gets an exception
    done = posting.finish_from_erp(session, setup.company, "PI-0042", "PPI-0042", Decimal(1800))
    assert done
    status = _status(session, invoice_id)
    assert status.status == "posted" and status.erp_posted_document_no == "PPI-0042"
    summary = session.execute(
        text("SELECT summary FROM pay.invoice_exception WHERE id = :e"),
        {"e": _exception(session, invoice_id, "gst")},
    ).scalar_one()
    assert "Rs 1800" in summary
    assert not posting.finish_from_erp(session, setup.company, "PI-0042", "PPI-0042", None)
