"""Matching against your local database: sample invoices against the fake BC POs and receipts.

Everything is rolled back at the end. Run with: scripts\\test.ps1 -Integration
"""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext, load_company, seed_demo_users
from app.integrations.bc.fake import FakeBcClient
from app.integrations.gsp.fake import FakeGstPortal
from app.integrations.storage.local import LocalFolderStorage
from app.rules.service import seed_default_rules
from app.services.bc_sync import sql as bc_sql
from app.services.bc_sync.sync import BcConnection, BcSync
from app.services.exceptions import service as exceptions
from app.services.invoices import review
from app.services.matching import service as matching
from app.services.validation.service import validate_invoice
from tests.test_invoices_db import (  # noqa: F401 - fixtures
    KEY,
    _invoice_id,
    _upload_and_read,
    _user,
    connection,
    session,
    storage,
)

pytestmark = pytest.mark.db

# Our own GSTINs for the test company (your local company owns the real ones).
TEST_GSTINS = {"27": "27AAPCZ9999Q1ZF", "29": "29AAPCZ9999Q1ZB"}


@dataclass
class Setup:
    company: CompanyContext
    bc: BcConnection
    changes: Path


@pytest.fixture
def setup(session: Session, tmp_path: Path) -> Iterator[Setup]:
    code = f"pytest-{uuid.uuid4().hex[:8]}"
    tenant_id = session.execute(
        text(bc_sql.SEED_TENANT), {"code": code, "name": "pytest"}
    ).scalar_one()
    company_id = session.execute(
        text(bc_sql.SEED_COMPANY),
        {"tenant_id": tenant_id, "name": "Pytest Co", "legal_name": "Pytest Co", "pan": None},
    ).scalar_one()
    connection_id = session.execute(
        text(bc_sql.SEED_CONNECTION),
        {"company_id": company_id, "environment_name": "fake", "erp_tenant_id": None,
         "erp_company_id": uuid.UUID(int=0), "base_url": "fake://bc",
         "auth_client_id": uuid.UUID(int=0), "secret_ref": "X"},
    ).scalar_one()  # fmt: skip
    bc = BcConnection(connection_id, company_id, "Pytest Co", "fake")
    changes = tmp_path / "fake_bc_changes.json"
    BcSync(session, FakeBcClient(changes_file=changes), bc, bank_hash_key=KEY, commit=False).run(
        "full"
    )
    for state, gstin in TEST_GSTINS.items():
        session.execute(
            text(
                "INSERT INTO pay.company_gst_registration (company_id, gstin, state_code) VALUES (:c, :g, :s)"
            ),
            {"c": company_id, "g": gstin, "s": state},
        )
    company = load_company(session, code, "Pytest Co")
    assert company is not None
    seed_demo_users(session, company)
    seed_default_rules(session)
    yield Setup(company, bc, changes)


def _ready(session: Session, storage: LocalFolderStorage, s: Setup, code: str) -> uuid.UUID:
    """Upload, read, bill to our test GSTIN, submit, validate and match a sample."""
    invoice_id = _invoice_id(session, _upload_and_read(session, storage, s.company, code))
    session.execute(
        text(
            "UPDATE pay.invoice i SET buyer_gst_registration_id = g.id FROM pay.company_gst_registration g "
            "WHERE i.id = :i AND g.company_id = :c AND g.state_code = substr(i.buyer_gstin, 1, 2)"
        ),
        {"i": invoice_id, "c": s.company.company_id},
    )
    review.submit(session, _user(session, s.company, "priya@example.com"), invoice_id)
    validate_invoice(session, s.company, invoice_id, gst_portal=FakeGstPortal())
    matching.match_invoice(session, s.company, invoice_id)
    return invoice_id


def _state(session: Session, invoice_id: uuid.UUID) -> tuple[str, str | None, set[str]]:
    status = session.execute(
        text("SELECT status FROM pay.invoice WHERE id = :i"), {"i": invoice_id}
    ).scalar_one()
    run = session.execute(
        text("SELECT status FROM pay.match_run WHERE invoice_id = :i AND is_current"),
        {"i": invoice_id},
    ).scalar()
    open_types = (
        session.execute(
            text(
                "SELECT exception_type FROM pay.invoice_exception WHERE invoice_id = :i "
                "AND status IN ('open', 'in_progress', 'waiting_vendor')"
            ),
            {"i": invoice_id},
        )
        .scalars()
        .all()
    )
    return status, run, set(open_types)


def _exception(session: Session, invoice_id: uuid.UUID, kind: str) -> Any:
    return session.execute(
        text(
            "SELECT id FROM pay.invoice_exception WHERE invoice_id = :i AND exception_type = :t "
            "AND status IN ('open', 'in_progress', 'waiting_vendor')"
        ),
        {"i": invoice_id, "t": kind},
    ).scalar_one()


def test_exact_matches_are_ready_for_approval(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    for code in ("A", "BC", "E", "H"):
        status, run, problems = _state(session, _ready(session, storage, setup, code))
        # Ready for approval; clean ones under Rs 1 lakh are approved and queued for posting (A7)
        assert status in ("pending_approval", "posting") and (run, problems) == (
            "matched",
            set(),
        ), code
    a = session.execute(
        text(
            "SELECT count(*) FROM pay.match_allocation al JOIN pay.match_run m ON m.id = al.match_run_id "
            "JOIN pay.invoice i ON i.id = m.invoice_id WHERE m.is_current AND i.invoice_no = 'INV/2026/778' "
            "AND i.company_id = :c"
        ),
        {"c": setup.company.company_id},
    ).scalar_one()
    assert a == 3  # rod from GRN-501 + GRN-502, plates from GRN-501


def test_price_variance_and_debit_note(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    invoice_id = _ready(session, storage, setup, "F")
    assert _state(session, invoice_id) == ("exception", "variance", {"price_variance"})
    exc_id = _exception(session, invoice_id, "price_variance")
    anita = _user(session, setup.company, "anita@example.com")
    detail = exceptions.detail(session, anita, exc_id)
    assert detail["variances"][0]["variance_amount"] == Decimal("500.00")
    assert detail["variances"][0]["debit_note_total"] == Decimal("590.00")
    with pytest.raises(exceptions.ExceptionError) as denied:
        exceptions.decide_variance(
            session, _user(session, setup.company, "ravi@example.com"), exc_id, "accept", None
        )
    assert denied.value.status_code == 403
    exceptions.decide_variance(session, anita, exc_id, "debit_note", "Recover 0.50 per bolt")
    validate_invoice(session, setup.company, invoice_id, gst_portal=FakeGstPortal())
    matching.match_invoice(session, setup.company, invoice_id)  # the decision is remembered
    assert _state(session, invoice_id) == ("pending_approval", "variance", set())


def test_already_invoiced_goods(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    invoice_id = _ready(session, storage, setup, "G")
    assert _state(session, invoice_id) == ("exception", "unmatched", {"quantity_variance"})


def test_second_invoice_cannot_claim_the_same_goods(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    first = _ready(session, storage, setup, "BC")
    session.execute(
        text("UPDATE pay.invoice SET created_at = created_at - interval '1 hour' WHERE id = :i"),
        {"i": first},
    )
    second = _invoice_id(session, _upload_and_read(session, storage, setup.company, "X-NEARDUP"))
    review.submit(session, _user(session, setup.company, "priya@example.com"), second)
    matching.match_invoice(session, setup.company, second)
    assert "quantity_variance" in _state(session, second)[2]


def test_missing_receipt_matches_after_the_goods_arrive(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    invoice_id = _ready(session, storage, setup, "D")
    assert _state(session, invoice_id) == ("exception", "unmatched", {"missing_receipt"})
    ravi = _user(session, setup.company, "ravi@example.com")
    exceptions.decide_variance(
        session, ravi, _exception(session, invoice_id, "missing_receipt"), "wait_for_receipt", None
    )

    FakeBcClient(changes_file=setup.changes).receive("PO-1004", Decimal(40))
    BcSync(
        session, FakeBcClient(changes_file=setup.changes), setup.bc, bank_hash_key=KEY, commit=False
    ).run("delta")
    assert matching.requeue_waiting(session, setup.company) == 1
    matching.match_invoice(session, setup.company, invoice_id)  # what the queued job does
    status, run, problems = _state(session, invoice_id)
    assert (run, problems) == ("matched", set()) and status in ("pending_approval", "posting")


def test_person_picks_the_po_line(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    invoice_id = _ready(session, storage, setup, "A")  # Rs 1.27 lakh: waits for an approver
    invoice = session.execute(
        text("SELECT * FROM pay.invoice WHERE id = :i"), {"i": invoice_id}
    ).one()
    view = matching.view(session, setup.company, invoice)
    assert view is not None and view["run"]["status"] == "matched"
    po_line = next(p for p in view["po_lines"] if p["po_no"] == "PO-1001" and p["line_no"] == 10000)
    matching.pick_po_line(
        session,
        setup.company,
        invoice_id,
        1,
        po_line["id"],
        _user(session, setup.company, "priya@example.com").id,
    )
    matching.match_invoice(session, setup.company, invoice_id)
    methods = (
        session.execute(
            text(
                "SELECT a.method FROM pay.match_allocation a JOIN pay.match_run m ON m.id = a.match_run_id "
                "JOIN pay.invoice_line l ON l.id = a.invoice_line_id WHERE m.invoice_id = :i AND m.is_current "
                "AND l.line_no = 1"
            ),
            {"i": invoice_id},
        )
        .scalars()
        .all()
    )
    assert set(methods) == {"manual"}
