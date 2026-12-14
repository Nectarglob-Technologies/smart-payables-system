"""ITC reconciliation, MSME deadlines and escalation against your local database (fake BC and
fake GST portal). Uses the fixtures from test_matching_db.py; everything is rolled back.
Run with: scripts\\test.ps1 -Integration
"""

import dataclasses
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.integrations.bc.fake import FakeBcClient
from app.integrations.gsp.base import Gstr2bReturn
from app.integrations.gsp.fake import FakeGstPortal
from app.integrations.storage.local import LocalFolderStorage
from app.services import escalation
from app.services.bc_sync.sync import BcSync
from app.services.exceptions import service as exceptions
from app.services.itc import service as itc
from app.services.matching.service import match_invoice
from app.services.msme import service as msme
from app.services.validation.service import validate_invoice
from tests.test_approvals_db import _send_postings
from tests.test_invoices_db import KEY, _user, connection, session, storage  # noqa: F401
from tests.test_matching_db import TEST_GSTINS, Setup, _ready, setup  # noqa: F401

pytestmark = pytest.mark.db

# The fake 2B is keyed by the sample invoices' buyer GSTINs; the test company has its own.
SAMPLE_GSTINS = {"27": "27AABCS1234K1ZG", "29": "29AABCS1234K1ZC"}


class SamplePortal:
    """The fake GSTR-2B, as if it were the test company's."""

    def gstr2b(self, gstin: str, period: str) -> Gstr2bReturn:
        portal = FakeGstPortal().gstr2b(SAMPLE_GSTINS[gstin[:2]], period)
        return dataclasses.replace(portal, gstin=gstin)


def _registration(session: Session, s: Setup, state: str = "27") -> uuid.UUID:
    return uuid.UUID(
        str(
            session.execute(
                text("SELECT id FROM pay.company_gst_registration WHERE gstin = :g"),
                {"g": TEST_GSTINS[state]},
            ).scalar_one()
        )
    )


def _invoice(session: Session, invoice_id: uuid.UUID) -> Any:
    return session.execute(text("SELECT * FROM pay.invoice WHERE id = :i"), {"i": invoice_id}).one()


def _open(session: Session, invoice_id: uuid.UUID, kind: str) -> Any:
    return session.execute(
        text(
            "SELECT * FROM pay.invoice_exception WHERE invoice_id = :i AND exception_type = :t "
            "AND status IN ('open', 'in_progress', 'waiting_vendor')"
        ),
        {"i": invoice_id, "t": kind},
    ).first()


def _results(session: Session, s: Setup, period: str = "202611") -> dict[str, Any]:
    data = itc.list_results(session, s.company, _registration(session, s), period)
    return {(r["invoice_no"] or r["document_no"]): r for r in data["rows"]}


def test_gstr2b_reconciliation_and_tax_decisions(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    a = _ready(session, storage, setup, "A")  # in the 2B as billed
    e = _ready(session, storage, setup, "E")  # Apex reported a lower taxable value
    out = itc.fetch_and_reconcile(
        session, setup.company, _registration(session, setup), "202611", SamplePortal()
    )
    assert out["counts"]["matched"] >= 1 and out["counts"]["amount_mismatch"] == 1
    rows = _results(session, setup)
    assert rows["INV/2026/778"]["status"] == "matched"
    assert rows["INV/2026/801"]["status"] == "amount_mismatch"
    assert rows["PF/26-27/1199"]["status"] == "missing_in_books"  # never received by us
    assert _invoice(session, a).itc_status == "matched"
    assert _invoice(session, e).itc_status == "mismatch"
    exc = _open(session, e, "itc_risk")
    assert exc is not None and exc.assigned_role == "tax"
    assert _open(session, a, "itc_risk") is None

    # fetching again doesn't duplicate anything
    itc.fetch_and_reconcile(
        session, setup.company, _registration(session, setup), "202611", SamplePortal()
    )
    count = session.execute(
        text("SELECT count(*) FROM pay.invoice_exception WHERE invoice_id = :i"), {"i": e}
    ).scalar_one()
    assert count == 1

    recon_id = _results(session, setup)["INV/2026/801"]["id"]
    priya = _user(session, setup.company, "priya@example.com")
    with pytest.raises(itc.ItcError) as denied:
        itc.decide(session, priya, recon_id, "hold_payment", None)
    assert denied.value.status_code == 403
    neha = _user(session, setup.company, "neha@example.com")
    with pytest.raises(itc.ItcError) as no_reason:
        itc.decide(session, neha, recon_id, "not_eligible", "")
    assert no_reason.value.status_code == 422
    itc.decide(session, neha, recon_id, "hold_payment", "Apex to amend GSTR-1")
    inv = _invoice(session, e)
    assert inv.payment_hold and inv.payment_hold_reason.startswith("ITC: ")
    assert _open(session, e, "itc_risk") is not None  # a hold doesn't settle it

    itc.decide(session, neha, recon_id, "accept_2b", "Claim as per 2B")
    assert _open(session, e, "itc_risk") is None
    assert _invoice(session, e).itc_status == "matched"
    itc.release_hold(session, neha, e)
    assert not _invoice(session, e).payment_hold


def test_late_filing_clears_the_exception(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    fake = FakeBcClient(changes_file=setup.changes)
    fake.receive("PO-1004", Decimal(40))  # D waits for these goods
    BcSync(session, fake, setup.bc, bank_hash_key=KEY, commit=False).run("delta")
    d = _ready(session, storage, setup, "D")  # Bright IT, billed to our Karnataka GSTIN
    assert _invoice(session, d).status in ("pending_approval", "posting")
    ka = _registration(session, setup, "29")
    itc.fetch_and_reconcile(session, setup.company, ka, "202611", SamplePortal())
    assert _invoice(session, d).itc_status == "missing_in_2b"
    assert _open(session, d, "itc_risk") is not None
    itc.fetch_and_reconcile(session, setup.company, ka, "202612", SamplePortal())  # filed late
    assert _invoice(session, d).itc_status == "matched"
    assert _open(session, d, "itc_risk") is None
    closed = session.execute(
        text(
            "SELECT resolution_code FROM pay.invoice_exception WHERE invoice_id = :i "
            "AND exception_type = 'itc_risk'"
        ),
        {"i": d},
    ).scalar_one()
    assert closed == "auto_cleared"


def test_vendor_credit_note_is_linked_to_our_debit_note(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    f = _ready(session, storage, setup, "F")
    anita = _user(session, setup.company, "anita@example.com")
    exceptions.decide_variance(
        session,
        anita,
        session.execute(
            text(
                "SELECT id FROM pay.invoice_exception WHERE invoice_id = :i "
                "AND exception_type = 'price_variance'"
            ),
            {"i": f},
        ).scalar_one(),
        "debit_note",
        "Recover",
    )
    validate_invoice(session, setup.company, f, gst_portal=FakeGstPortal())
    match_invoice(session, setup.company, f)  # ready for approval: the debit note is created
    note = session.execute(
        text("SELECT id, status FROM pay.debit_note WHERE invoice_id = :i"), {"i": f}
    ).one()
    session.execute(
        text("UPDATE pay.debit_note SET status = 'posted' WHERE id = :d"), {"d": note.id}
    )
    out = itc.fetch_and_reconcile(
        session, setup.company, _registration(session, setup), "202612", SamplePortal()
    )
    assert out["credit_notes_linked"] == 1
    row = session.execute(
        text("SELECT status, vendor_credit_note_no FROM pay.debit_note WHERE id = :d"),
        {"d": note.id},
    ).one()
    assert (row.status, row.vendor_credit_note_no) == (
        "vendor_credit_note_received",
        "PF/CN/26-27/014",
    )


def test_msme_deadline_warning_and_payment(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    h = _ready(session, storage, setup, "H")  # Shree Packaging: micro, manufacturing, 30 days
    _send_postings(session, setup)
    inv = _invoice(session, h)
    assert inv.status == "posted" and inv.msme_pay_by_date is not None
    accepted = session.execute(
        text(
            "SELECT max(gr.receipt_date) FROM pay.match_allocation a "
            "JOIN pay.match_run m ON m.id = a.match_run_id AND m.is_current "
            "JOIN pay.goods_receipt_line l ON l.id = a.goods_receipt_line_id "
            "JOIN pay.goods_receipt gr ON gr.id = l.goods_receipt_id WHERE m.invoice_id = :i"
        ),
        {"i": h},
    ).scalar_one()
    assert inv.msme_pay_by_date == accepted + timedelta(days=30)

    msme.check(session, setup.company, inv.msme_pay_by_date - timedelta(days=10))
    assert _open(session, h, "msme_due") is None  # more than 7 days left
    msme.check(session, setup.company, inv.msme_pay_by_date - timedelta(days=3))
    exc = _open(session, h, "msme_due")
    assert exc is not None and (exc.assigned_role, exc.severity) == ("finance_head", "high")
    msme.check(session, setup.company, inv.msme_pay_by_date + timedelta(days=1))
    assert _open(session, h, "msme_due").severity == "critical"

    fake = FakeBcClient(changes_file=setup.changes)
    fake.pay(inv.invoice_no)
    BcSync(session, fake, setup.bc, bank_hash_key=KEY, commit=False).run("delta")
    assert _invoice(session, h).payment_status == "paid"
    msme.check(session, setup.company, inv.msme_pay_by_date + timedelta(days=1))
    assert _open(session, h, "msme_due") is None


def test_trader_is_not_covered(session: Session, storage: LocalFolderStorage, setup: Setup) -> None:
    session.execute(
        text(
            "UPDATE pay.vendor SET msme_activity = 'trading' "
            "WHERE company_id = :c AND erp_no = 'SP-V004'"
        ),
        {"c": setup.company.company_id},
    )
    h = _ready(session, storage, setup, "H")
    assert _invoice(session, h).msme_pay_by_date is None
    assert msme.overview(session, setup.company, date(2026, 12, 8))["rows"] == []


def test_overdue_exception_is_escalated_twice(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    g = _ready(session, storage, setup, "G")  # quantity variance -> stores
    exc = _open(session, g, "quantity_variance")
    period = exc.sla_due_at - exc.created_at
    meera = _user(session, setup.company, "meera@example.com")
    assert not exceptions.can_act(meera, exc)
    later = datetime.now(UTC) + period + timedelta(minutes=1)
    assert escalation.run(session, setup.company, later)["escalated"] >= 1
    assert _open(session, g, "quantity_variance").escalation_level == 1
    escalation.run(session, setup.company, later)  # not again within the next period
    assert _open(session, g, "quantity_variance").escalation_level == 1
    escalation.run(session, setup.company, later + period + timedelta(minutes=1))
    exc = _open(session, g, "quantity_variance")
    assert exc.escalation_level == 2 and exceptions.can_act(meera, exc)
    mine = {r.id for r in exceptions.list_exceptions(session, meera, "mine")}
    assert exc.id in mine
    badge = escalation.attention(session, meera)
    assert badge["exceptions"] >= 1 and badge["escalated"] >= 1
