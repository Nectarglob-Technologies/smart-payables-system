"""Invoice intake, extraction and review against your local database (fake BC + fake AI).

All inside one transaction that is rolled back: nothing is left behind, and your own company,
invoices and jobs are untouched. Files go to a temporary folder.
Run with: scripts\\test.ps1 -Integration
"""

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

from app.ai.fake import FakeInvoiceExtractor
from app.api.deps import get_company
from app.core.config import Settings, get_settings
from app.core.users import CompanyContext, CurrentUser, load_company, load_user, seed_demo_users
from app.db.session import get_engine, get_session
from app.integrations.bc.fake import FakeBcClient
from app.integrations.storage.local import LocalFolderStorage
from app.main import app
from app.samples.invoices import SAMPLES, render
from app.services.bc_sync import sql as bc_sql
from app.services.bc_sync.sync import BcConnection, BcSync
from app.services.invoices import intake, review
from app.services.invoices.extraction import extract_document

pytestmark = pytest.mark.db
KEY = b"test-key"


@pytest.fixture
def connection() -> Iterator[Connection]:
    conn = get_engine().connect()
    transaction = conn.begin()
    try:
        yield conn
    finally:
        transaction.rollback()
        conn.close()


@pytest.fixture
def session(connection: Connection) -> Iterator[Session]:
    db = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def company(session: Session) -> CompanyContext:
    """A pytest company with the fake BC vendors, items and orders synced."""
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
    connection = BcConnection(connection_id, company_id, "Pytest Co", "fake")
    BcSync(session, FakeBcClient(), connection, bank_hash_key=KEY, commit=False).run("full")
    found = load_company(session, code, "Pytest Co")
    assert found is not None
    seed_demo_users(session, found)
    return found


@pytest.fixture
def storage(tmp_path: Path) -> LocalFolderStorage:
    return LocalFolderStorage(tmp_path)


def _user(session: Session, company: CompanyContext, email: str) -> CurrentUser:
    user = load_user(session, company, email)
    assert user is not None
    return user


def _upload_and_read(
    session: Session, storage: LocalFolderStorage, company: CompanyContext, code: str
) -> uuid.UUID:
    """Uploads a sample and runs the extraction job's work; returns the document id."""
    priya = _user(session, company, "priya@example.com")
    sample = SAMPLES[code]
    result = intake.upload(session, storage, priya, sample.filename, render(sample).pdf)
    assert result.outcome == "uploaded", result
    assert result.document_id is not None
    extract_document(
        session, storage=storage, extractor=FakeInvoiceExtractor(), company=company,
        document_id=result.document_id, bank_key=KEY,
    )  # fmt: skip
    return result.document_id


def _invoice_id(session: Session, document_id: uuid.UUID) -> uuid.UUID:
    return uuid.UUID(
        str(
            session.execute(
                text("SELECT id FROM pay.invoice WHERE document_id = :d"), {"d": document_id}
            ).scalar_one()
        )
    )


def test_sample_becomes_an_invoice_to_review(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    invoice_id = _invoice_id(session, _upload_and_read(session, storage, company, "A"))
    d = review.detail(session, company, invoice_id)
    assert d["status"] == "needs_review"
    assert d["vendor"]["vendor_no"] == "SP-V001"
    assert d["header"]["invoice_date"] == "2026-11-12"
    assert d["header"]["grand_total"] == "127440.00"
    assert d["header"]["bank_account_no"] == "XXXX9087"
    assert d["fields"]["invoice_date"]["raw"] == "12-11-2026"
    assert [line["item_no"] for line in d["lines"]] == ["SP-ROD12", "SP-PLATE5"]
    assert d["supply_type"] == "inter_state"
    assert not [c for c in d["checks"] if c["level"] == "error"]


def test_bank_number_is_never_stored(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    _upload_and_read(session, storage, company, "X-BANK")
    found = session.execute(
        text(
            "SELECT count(*) FROM pay.extracted_field WHERE raw_value LIKE '%99887766554433%' "
            "OR normalized_value LIKE '%99887766554433%'"
        )
    ).scalar_one()
    assert found == 0
    last4 = session.execute(
        text(
            "SELECT bank_account_last4 FROM pay.invoice WHERE company_id = :c AND invoice_no = 'INV/2026/812'"
        ),
        {"c": company.company_id},
    ).scalar_one()
    assert last4 == "4433"


def test_same_file_twice_is_refused(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    _upload_and_read(session, storage, company, "A")
    priya = _user(session, company, "priya@example.com")
    again = intake.upload(session, storage, priya, "copy.pdf", render(SAMPLES["A"]).pdf)
    assert again.outcome == "duplicate" and "INV/2026/778" in again.message
    assert intake.upload(session, storage, priya, "virus.exe", b"MZ").outcome == "rejected"
    assert intake.upload(session, storage, priya, "fake.pdf", b"hello").outcome == "rejected"


def test_same_invoice_in_another_file_is_a_duplicate(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    _upload_and_read(session, storage, company, "A")
    d = review.detail(
        session, company, _invoice_id(session, _upload_and_read(session, storage, company, "X-DUP"))
    )
    assert d["status"] == "duplicate" and d["duplicate_of"]["invoice_no"] == "INV/2026/778"
    assert not d["can_edit"]


def test_poor_scan_is_fixed_by_hand_then_submitted(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    priya = _user(session, company, "priya@example.com")
    invoice_id = _invoice_id(session, _upload_and_read(session, storage, company, "X-LOW"))
    d = review.detail(session, company, invoice_id)
    assert d["vendor"]["vendor_no"] == "SP-V002"  # found by name: the GSTIN was misread
    with pytest.raises(review.ReviewError, match="Invoice date is missing"):
        review.submit(session, priya, invoice_id)
    with pytest.raises(review.ReviewError) as bad:
        review.correct_field(session, priya, invoice_id, "invoice_date", "31/31/2026", bank_key=KEY)
    assert bad.value.status_code == 422

    review.correct_field(session, priya, invoice_id, "invoice_date", "20/11/2026", bank_key=KEY)
    review.correct_field(
        session, priya, invoice_id, "vendor_gstin", "27AADCP4321Q1Z3", bank_key=KEY
    )
    review.correct_field(session, priya, invoice_id, "qty", "100", line_no=1, bank_key=KEY)
    d = review.detail(session, company, invoice_id)
    assert d["header"]["invoice_date"] == "2026-11-20"
    assert d["fields"]["invoice_date"]["corrected_by"] == "Priya (AP clerk)"
    assert d["supply_type"] == "intra_state"

    review.submit(session, priya, invoice_id)
    assert review.detail(session, company, invoice_id)["status"] == "validating"
    with pytest.raises(review.ReviewError) as locked:
        review.correct_field(session, priya, invoice_id, "invoice_no", "X", bank_key=KEY)
    assert locked.value.status_code == 409
    review.send_back(
        session, _user(session, company, "kavita@example.com"), invoice_id, "check qty"
    )
    assert review.detail(session, company, invoice_id)["status"] == "needs_review"

    actions = (
        session.execute(
            text("SELECT action FROM pay.audit_log WHERE entity_id = :id ORDER BY id"),
            {"id": invoice_id},
        )
        .scalars()
        .all()
    )
    assert actions.count("invoice.field_corrected") == 3
    assert actions[-2:] == ["invoice.submitted", "invoice.sent_back"]


def test_correction_cannot_create_a_duplicate_number(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    _upload_and_read(session, storage, company, "BC")
    invoice_id = _invoice_id(session, _upload_and_read(session, storage, company, "F"))
    with pytest.raises(review.ReviewError, match="already has invoice"):
        review.correct_field(
            session, _user(session, company, "priya@example.com"), invoice_id, "invoice_no",
            "PF/26-27/1150", bank_key=KEY,
        )  # fmt: skip


def test_quotation_then_manual_entry(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    document_id = _upload_and_read(session, storage, company, "X-QUOTE")
    doc = session.execute(
        text("SELECT status, document_type FROM pay.document WHERE id = :d"), {"d": document_id}
    ).one()
    assert (doc.status, doc.document_type) == ("extracted", "not_an_invoice")
    priya = _user(session, company, "priya@example.com")
    invoice_id = review.enter_manually(session, priya, document_id)
    line_no = review.add_line(session, priya, invoice_id)
    review.correct_field(
        session, priya, invoice_id, "taxable_amount", "1,000", line_no=line_no, bank_key=KEY
    )
    review.correct_field(
        session, priya, invoice_id, "cgst_amount", "90", line_no=line_no, bank_key=KEY
    )
    assert (
        review.detail(session, company, invoice_id)["lines"][0]["values"]["line_total"] == "1090.00"
    )
    review.delete_line(session, priya, invoice_id, line_no)
    assert review.detail(session, company, invoice_id)["lines"] == []


def test_missing_file_fails_and_can_be_retried(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    priya = _user(session, company, "priya@example.com")
    result = intake.upload(session, storage, priya, "gone.pdf", b"%PDF-1.4 gone")
    assert result.document_id is not None
    for path in storage.root.rglob("*.pdf"):
        path.unlink()
    with pytest.raises(FileNotFoundError):
        extract_document(
            session, storage=storage, extractor=FakeInvoiceExtractor(), company=company,
            document_id=result.document_id, bank_key=KEY,
        )  # fmt: skip
    status = session.execute(
        text("SELECT status FROM pay.document WHERE id = :d"), {"d": result.document_id}
    ).scalar()
    assert status == "failed"
    review.retry_extraction(
        session, _user(session, company, "kavita@example.com"), result.document_id
    )
    status = session.execute(
        text("SELECT status FROM pay.document WHERE id = :d"), {"d": result.document_id}
    ).scalar()
    assert status == "received"


def test_api_upload_review_submit(
    session: Session, company: CompanyContext, tmp_path: Path
) -> None:
    settings = get_settings().model_copy(update={"storage_local_root": tmp_path})

    def use_session() -> Iterator[Session]:
        yield session

    def use_settings() -> Settings:
        return settings

    app.dependency_overrides[get_session] = use_session
    app.dependency_overrides[get_company] = lambda: company
    app.dependency_overrides[get_settings] = use_settings
    try:
        client = TestClient(app)
        priya = {"X-User-Email": "priya@example.com"}
        ravi = {"X-User-Email": "ravi@example.com"}
        files: Any = [
            ("files", (s.filename, render(s).pdf, "application/pdf"))
            for s in (SAMPLES["BC"], SAMPLES["A"])
        ]
        assert client.post("/api/v1/invoices/upload", files=files, headers=ravi).status_code == 403
        uploaded = client.post("/api/v1/invoices/upload", files=files, headers=priya).json()
        assert [u["outcome"] for u in uploaded] == ["uploaded", "uploaded"]
        again = client.post("/api/v1/invoices/upload", files=files[:1], headers=priya).json()
        assert again[0]["outcome"] == "duplicate"

        for u in uploaded:  # what the worker would do
            extract_document(
                session, storage=LocalFolderStorage(tmp_path), extractor=FakeInvoiceExtractor(),
                company=company, document_id=uuid.UUID(u["document_id"]), bank_key=KEY,
            )  # fmt: skip
        inbox = client.get("/api/v1/invoices", headers=ravi).json()  # anyone may look
        row = next(r for r in inbox if r["invoice_no"] == "PF/26-27/1150")
        assert row["invoice_status"] == "needs_review" and row["vendor_no"] == "SP-V002"

        pdf = client.get(f"/api/v1/documents/{row['document_id']}/file", headers=ravi)
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

        url = f"/api/v1/invoices/{row['invoice_id']}"
        assert client.get(url, headers=ravi).json()["header"]["grand_total"] == "11328.00"
        change = {"field": "due_date", "value": "15-12-2026"}
        assert client.post(f"{url}/fields", json=change, headers=ravi).status_code == 403
        assert client.post(f"{url}/fields", json=change, headers=priya).status_code == 200
        bad = client.post(
            f"{url}/fields", json={"field": "grand_total", "value": "lots"}, headers=priya
        )
        assert bad.status_code == 422
        assert client.post(f"{url}/submit", headers=priya).status_code == 200
        assert client.post(f"{url}/submit", headers=priya).status_code == 409
        assert (
            client.post(f"{url}/send-back", json={}, headers=priya).status_code == 403
        )  # manager only
    finally:
        app.dependency_overrides.clear()
