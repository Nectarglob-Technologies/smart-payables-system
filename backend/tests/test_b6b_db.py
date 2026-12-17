"""B6b against your local database (fake BC): TDS, credit memos, imports and exchange rates.

Uses the fixtures from test_matching_db.py; everything is rolled back at the end.
Run with: scripts\\test.ps1 -Integration
"""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.integrations.erp.base import PostedDocument
from app.integrations.gsp.fake import FakeGstPortal
from app.integrations.storage.local import LocalFolderStorage
from app.services import audit, tds
from app.services.approvals import posting
from app.services.approvals import service as approvals
from app.services.exceptions import service as exceptions
from app.services.invoices import customs, review
from app.services.matching.service import match_invoice
from app.services.validation.service import validate_invoice
from tests.test_approvals_db import _request, _send_postings, _status
from tests.test_invoices_db import (  # noqa: F401 - fixtures
    _invoice_id,
    _upload_and_read,
    _user,
    connection,
    session,
    storage,
)
from tests.test_matching_db import KEY, Setup, _exception, _ready, setup  # noqa: F401 - fixtures

pytestmark = pytest.mark.db


def _open_summary(session: Session, invoice_id: uuid.UUID, kind: str) -> str | None:
    return session.execute(
        text(
            "SELECT summary FROM pay.invoice_exception WHERE invoice_id = :i AND exception_type = :t "
            "AND status IN ('open', 'in_progress')"
        ),
        {"i": invoice_id, "t": kind},
    ).scalar()


def _approve(session: Session, s: Setup, subject_id: uuid.UUID) -> None:
    """Approves whatever is waiting, with a user who has the step's role."""
    users = {
        "approver": "suresh@example.com",
        "ap_manager": "kavita@example.com",
        "finance_head": "meera@example.com",
    }
    for _ in range(3):
        request = _request(session, subject_id)
        if request.status != "pending":
            return
        user = _user(session, s.company, users[request.approver_role])
        approvals.decide(session, user, request.id, "approve", None)


class Bc:
    """A BC that answers what we tell it to (create-only, its own GST/TDS, its own rate)."""

    def __init__(self, **doc: Any) -> None:
        self.doc = doc
        self.payloads: list[dict[str, Any]] = []

    def _answer(self, payload: dict[str, Any], prefix: str) -> PostedDocument:
        self.payloads.append(payload)
        return PostedDocument(f"{prefix}-0001", self.doc.get("posted_no", f"P{prefix}-0001"),
                              posted=self.doc.get("posted", True),
                              gst_amount=self.doc.get("gst"), tds_amount=self.doc.get("tds"),
                              exchange_rate=self.doc.get("rate"))  # fmt: skip

    def post_purchase_invoice(self, payload: dict[str, Any]) -> PostedDocument:
        return self._answer(payload, "PI")

    def create_credit_memo(self, payload: dict[str, Any]) -> PostedDocument:
        return self._answer(payload, "PCM")

    def post_customs_duty(self, payload: dict[str, Any]) -> PostedDocument:
        return self._answer(payload, "CD")

    def set_payment_hold(self, payload: dict[str, Any]) -> PostedDocument:
        return self._answer(payload, "HOLD")


def _send(session: Session, s: Setup, bc: Bc, message_type: str, aggregate_id: uuid.UUID) -> Any:
    message = session.execute(
        text(
            "SELECT id FROM pay.outbox_message WHERE aggregate_id = :a AND message_type = :t "
            "AND status IN ('pending', 'failed')"
        ),
        {"a": aggregate_id, "t": message_type},
    ).scalar_one()
    return posting.send(session, s.company, message, bc, final_attempt=True)  # type: ignore[arg-type]


# ------------------------------------------------------------------ TDS


def test_tds_is_suggested_changed_by_tax_and_compared_after_posting(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    invoice_id = _ready(session, storage, setup, "D")  # Bright IT: IT support 40 h x Rs 1,500
    summary = tds.summary(session, setup.company, invoice_id)
    (line,) = summary["lines"]
    assert (line["section"], line["source"], summary["expected"]) == ("1026", "rule", "1200.00")
    assert summary["payee"] == "other" and not summary["warnings"]  # a company, with a PAN

    neha = _user(session, setup.company, "neha@example.com")
    actor = audit.actor_for(neha)
    changed = tds.set_line(session, setup.company, invoice_id, 1, "1027", automatic=False,
                           actor=actor)  # fmt: skip
    assert changed["expected"] == "6000.00" and changed["lines"][0]["source"] == "manual"
    validate_invoice(session, setup.company, invoice_id, gst_portal=FakeGstPortal())
    match_invoice(session, setup.company, invoice_id)  # checked again: Tax's choice stays
    assert tds.summary(session, setup.company, invoice_id)["lines"][0]["section"] == "1027"
    none = tds.set_line(session, setup.company, invoice_id, 1, None, automatic=False, actor=actor)
    assert none["expected"] is None and none["lines"][0]["section"] is None
    back = tds.set_line(session, setup.company, invoice_id, 1, None, automatic=True, actor=actor)
    assert back["lines"][0]["section"] == "1026" and back["expected"] == "1200.00"
    with pytest.raises(ValueError, match="194X"):
        tds.set_line(session, setup.company, invoice_id, 1, "194X", automatic=False, actor=actor)

    # sent to BC with the section; BC deducted Rs 6,000 (it used another rate): Tax is told
    posting.queue_invoice(session, setup.company, invoice_id)  # (as if approved)
    bc = Bc(gst=Decimal("10800.00"), tds=Decimal("6000"))
    _send(session, setup, bc, "post_purchase_invoice", invoice_id)
    assert bc.payloads[0]["lines"][0]["tds_section"] == "1026"
    assert "Rs 6000" in (_open_summary(session, invoice_id, "tds") or "")
    row = session.execute(
        text("SELECT tds_section, tds_amount, erp_tds_amount FROM pay.invoice WHERE id = :i"),
        {"i": invoice_id},
    ).one()
    assert (row.tds_section, row.tds_amount, row.erp_tds_amount) == ("1026", 1200, 6000)


def test_no_tds_on_goods_and_bc_deducting_nothing_is_fine(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    goods = _ready(session, storage, setup, "BC")  # bolts: goods, no TDS
    assert tds.summary(session, setup.company, goods)["expected"] is None
    posting.mark_posted(session, setup.company, goods, "PI-1", "PPI-1", None,
                        sent_with_hold=False, tds_amount=Decimal(0))  # fmt: skip
    assert _open_summary(session, goods, "tds") is None
    freight = _ready(session, storage, setup, "E")  # rod + freight (a transport contract)
    lines = tds.summary(session, setup.company, freight)["lines"]
    assert [x["section"] for x in lines] == [None, "1024"]
    # below the yearly threshold BC deducts nothing: no exception
    tds.compare(session, setup.company, freight, Decimal(0))
    assert _open_summary(session, freight, "tds") is None


# ------------------------------------------------------------------ credit memos


def test_credit_memo_reverses_the_price_on_the_receipts_and_waits_for_posting_in_bc(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    invoice_id = _ready(session, storage, setup, "F")  # price difference
    anita = _user(session, setup.company, "anita@example.com")
    exceptions.decide_variance(
        session, anita, _exception(session, invoice_id, "price_variance"), "debit_note", None
    )
    validate_invoice(session, setup.company, invoice_id, gst_portal=FakeGstPortal())
    match_invoice(session, setup.company, invoice_id)
    note = session.execute(
        text("SELECT id, debit_note_no FROM pay.debit_note WHERE invoice_id = :i"),
        {"i": invoice_id},
    ).one()
    _approve(session, setup, invoice_id)
    _approve(session, setup, note.id)
    _send_postings(session, setup)  # the invoice (fake BC posts it), which queues the memo
    bc = Bc(posted=False, posted_no="")
    result = _send(session, setup, bc, "create_credit_memo", note.id)
    assert result["posted"] is False
    sent = bc.payloads[0]
    assert sent["applies_to_posted_no"].startswith("PPI-")
    assert sent["vendor_invoice_no"] == note.debit_note_no
    (line,) = sent["lines"]
    assert line["type"] == "charge" and line["item_no"]  # an item charge on the receipt lines
    assert sum(Decimal(a["share"]) for a in line["assignments"]) == 1
    state = session.execute(
        text("SELECT status, erp_document_no, erp_gst_amount FROM pay.debit_note WHERE id = :d"),
        {"d": note.id},
    ).one()
    assert (state.status, state.erp_document_no) == ("in_erp", "PCM-0001")

    # an accountant posts it in BC; BC's GST is Rs 20 off: Tax is told
    assert not posting.finish_credit_memo_from_erp(
        session, setup.company, note.id, {"status": "Created", "documentNo": "PCM-0001"}
    )
    done = posting.finish_credit_memo_from_erp(
        session, setup.company, note.id,
        {"status": "Posted", "documentNo": "PCM-0001", "postedDocumentNo": "PPCM-0009",
         "gstAmount": 110},
    )  # fmt: skip
    assert done
    state = session.execute(
        text("SELECT status, erp_credit_memo_no, erp_gst_amount FROM pay.debit_note WHERE id = :d"),
        {"d": note.id},
    ).one()
    assert (state.status, state.erp_credit_memo_no, state.erp_gst_amount) == (
        "posted", "PPCM-0009", 110,
    )  # fmt: skip
    assert "credit memo PPCM-0009" in (_open_summary(session, invoice_id, "gst") or "")


# ------------------------------------------------------------------ imports


def test_import_goes_in_usd_with_its_bill_of_entry_and_customs_duty(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    invoice_id = _invoice_id(session, _upload_and_read(session, storage, setup.company, "IMP"))
    session.execute(
        text(
            "UPDATE pay.invoice i SET buyer_gst_registration_id = g.id FROM pay.company_gst_registration g "
            "WHERE i.id = :i AND g.company_id = :c AND g.state_code = substr(i.buyer_gstin, 1, 2)"
        ),
        {"i": invoice_id, "c": setup.company.company_id},
    )
    priya = _user(session, setup.company, "priya@example.com")
    review.correct_field(session, priya, invoice_id, "exchange_rate", "84.25", bank_key=KEY)
    review.submit(session, priya, invoice_id)
    customs.save(
        session,
        _user(session, setup.company, "neha@example.com"),
        invoice_id,
        {"boe_no": "4471901", "boe_date": "2026-11-19", "port_code": "INNSA1",
         "assessable_value": "177000", "basic_customs_duty": "17700",
         "social_welfare_surcharge": "1770", "igst_paid": "35395"},
    )  # fmt: skip
    validate_invoice(session, setup.company, invoice_id, gst_portal=FakeGstPortal())
    match_invoice(session, setup.company, invoice_id)
    assert tds.summary(session, setup.company, invoice_id)["warnings"]  # no TDS on imports
    _approve(session, setup, invoice_id)

    # BC booked it at 88.00 (4.5% above the invoice's 84.25) and posted IGST of Rs 35,395
    bc = Bc(gst=Decimal("35395"), rate=Decimal("88.00"))
    _send(session, setup, bc, "post_purchase_invoice", invoice_id)
    sent = bc.payloads[0]
    assert sent["currency"] == "USD" and sent["exchange_rate"] == "84.250000"
    assert sent["bill_of_entry"] == {"no": "4471901", "date": "2026-11-19", "value": "177000.00"}
    goods = [x for x in sent["lines"] if x.get("receipt_no")]
    assert sum(Decimal(x["gst_assessable_value"]) for x in goods) == Decimal("177000.00")
    assert sum(Decimal(x["custom_duty_amount"]) for x in goods) == Decimal("19470.00")
    assert _status(session, invoice_id).status == "posted"
    assert _open_summary(session, invoice_id, "gst") is None  # BC's IGST = the Bill of Entry's
    assert "88.00" in (_open_summary(session, invoice_id, "exchange_rate") or "")

    # the customs duty: a separate invoice to the customs authority
    _send(session, setup, bc, "post_customs_duty", invoice_id)
    duty = bc.payloads[1]
    assert duty["duty"] == "19470.00" and duty["boe_no"] == "4471901"
    assert sum(Decimal(a["share"]) for a in duty["assignments"]) == 1
    boe = session.execute(
        text("SELECT erp_document_no FROM pay.bill_of_entry WHERE invoice_id = :i"),
        {"i": invoice_id},
    ).scalar_one()
    assert boe == "PCD-0001"


def test_quantity_not_received_is_not_stock_and_its_credit_memo_clears_it(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    from app.services.approvals import debit_notes

    invoice_id = _ready(session, storage, setup, "BC")  # bolts 500 (GRN-611) + 300 (GRN-612)
    session.execute(  # (auto-approved and queued already: queued again below)
        text("DELETE FROM pay.outbox_message WHERE aggregate_id = :i"), {"i": invoice_id}
    )
    # as if only 400 of the first 500 had arrived and the other 100 go back on a debit note
    line = session.execute(
        text(
            "SELECT l.id, a.id AS allocation_id, a.match_run_id FROM pay.invoice_line l "
            "JOIN pay.match_allocation a ON a.invoice_line_id = l.id "
            "JOIN pay.match_run m ON m.id = a.match_run_id AND m.is_current "
            "WHERE l.invoice_id = :i ORDER BY l.line_no, a.qty_allocated DESC LIMIT 1"
        ),
        {"i": invoice_id},
    ).one()
    session.execute(
        text("UPDATE pay.match_allocation SET qty_allocated = qty_allocated - 100 WHERE id = :a"),
        {"a": line.allocation_id},
    )
    session.execute(
        text(
            "INSERT INTO pay.variance (match_run_id, invoice_line_id, variance_type, "
            "expected_value, actual_value, variance_amount, within_tolerance, resolution) "
            "VALUES (:r, :l, 'quantity', 700, 800, 1200, false, 'debit_note')"
        ),
        {"r": line.match_run_id, "l": line.id},
    )
    posting.queue_invoice(session, setup.company, invoice_id)  # (as if approved)
    bc = Bc()
    _send(session, setup, bc, "post_purchase_invoice", invoice_id)
    sent = [x for x in bc.payloads[0]["lines"] if x["invoice_line_no"] == 1]
    difference = [x for x in sent if x.get("type") == "difference"]
    assert len(difference) == 1 and Decimal(difference[0]["qty"]) == 100  # a G/L line in BC
    assert difference[0]["receipt_no"] is None

    (note_id,) = debit_notes.create_for_invoice(session, setup.company, invoice_id)
    session.execute(
        text("UPDATE pay.debit_note SET status = 'approved' WHERE id = :d"), {"d": note_id}
    )
    posting.queue_credit_memo(session, setup.company, note_id)
    _send(session, setup, bc, "create_credit_memo", note_id)
    (memo_line,) = bc.payloads[1]["lines"]
    assert memo_line["type"] == "difference" and memo_line["item_no"] == difference[0]["item_no"]
    assert memo_line["unit_cost"] == "1200.00"
    assert bc.payloads[1]["applies_to_posted_no"] == "PPI-0001"
