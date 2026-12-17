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


# ------------------------------------------------------------------ B2: workbench


def _add_line(
    session: Session, invoice_id: uuid.UUID, no: int, text_: str, sac: str, amount: int
) -> None:
    """A service line added to a read invoice (header totals left alone)."""
    session.execute(
        text(
            "INSERT INTO pay.invoice_line (invoice_id, line_no, description, hsn_sac_code, qty, "
            "unit_price, taxable_amount, gst_rate, line_total) "
            "VALUES (:i, :n, :d, :s, 1, :a, :a, 18, :t)"
        ),
        {
            "i": invoice_id,
            "n": no,
            "d": text_,
            "s": sac,
            "a": amount,
            "t": amount * Decimal("1.18"),
        },
    )


def _statuses(session: Session, invoice_id: uuid.UUID) -> dict[str, str]:
    rows = session.execute(
        text("SELECT exception_type, status FROM pay.invoice_exception WHERE invoice_id = :i"),
        {"i": invoice_id},
    ).all()
    return {r[0]: r[1] for r in rows}


def test_workbench_decisions_and_unordered_charge(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    from app.services.approvals import debit_notes
    from app.services.approvals import sql as aq
    from app.services.matching import workbench

    invoice_id = _ready(session, storage, setup, "F")  # bolts billed 0.50 above the PO rate
    _add_line(session, invoice_id, 9, "Loading and unloading charges", "996719", 3000)
    matching.match_invoice(session, setup.company, invoice_id)
    view = workbench.view(session, setup.company, invoice_id)
    diffs = {d["variance_type"]: d for line in view["lines"] for d in line["differences"]}
    assert set(diffs) == {"price", "extra_charge"}
    assert [a["action"] for a in diffs["extra_charge"]["actions"]] == ["accept", "debit_note"]
    assert view["lines"][1]["charge_type"] == "loading"
    assert view["totals"]["undecided"] == Decimal("3500.00")
    assert _statuses(session, invoice_id)["missing_po"] == "open"

    ravi = _user(session, setup.company, "ravi@example.com")  # stores: not their difference
    with pytest.raises(workbench.WorkbenchError) as denied:
        workbench.decide(
            session, ravi, invoice_id, [{"variance_id": diffs["price"]["id"], "action": "accept"}]
        )
    assert denied.value.status_code == 403
    with pytest.raises(workbench.WorkbenchError):  # holding isn't an option for a price
        workbench.decide(
            session,
            _user(session, setup.company, "kavita@example.com"),
            invoice_id,
            [{"variance_id": diffs["price"]["id"], "action": "wait_for_receipt"}],
        )

    result = workbench.decide(
        session,
        _user(session, setup.company, "kavita@example.com"),
        invoice_id,
        [{"variance_id": d["id"], "action": "debit_note"} for d in diffs.values()],
    )
    assert sorted(result["closed"]) == ["missing_po", "price_variance"]
    view = workbench.view(session, setup.company, invoice_id)
    assert view["totals"]["debit_note"] == Decimal("3500.00")
    assert view["totals"]["to_pay"] == view["totals"]["billed"] - Decimal("3500.00")
    lines = [
        debit_notes.line_from_variance(r)
        for r in session.execute(text(aq.NEW_DEBIT_NOTE_VARIANCES), {"invoice_id": invoice_id})
    ]
    assert any(line["description"].startswith("Charge not ordered") for line in lines)


def test_workbench_receipts_and_transport_charge(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    from app.services.matching import workbench

    kavita = _user(session, setup.company, "kavita@example.com")
    invoice_id = _ready(session, storage, setup, "A")  # rod from GRN-501 + GRN-502
    view = workbench.view(session, setup.company, invoice_id)
    rod = {r["receipt_no"]: r for r in view["lines"][0]["receipts"] if r["po_no"] == "PO-1001"}
    assert rod["GRN-501"]["available"] == Decimal("600")
    workbench.set_receipts(
        session,
        kavita,
        invoice_id,
        1,
        [{"receipt_line_id": rod["GRN-502"]["id"], "qty": "400"},
         {"receipt_line_id": rod["GRN-501"]["id"], "qty": "600"}],
    )  # fmt: skip
    matching.match_invoice(session, setup.company, invoice_id)
    view = workbench.view(session, setup.company, invoice_id)
    assert {m["method"] for m in view["lines"][0]["matched"]} == {"manual"}
    assert view["lines"][0]["receipts"][0]["picked"] is not None

    # The transporter's freight spread over Apex's receipt GRN-501 by value
    _add_line(session, invoice_id, 3, "Freight charges Pune", "996511", 5000)
    found = workbench.charge_receipts(session, setup.company, "GRN-501")
    assert {r["receipt_no"] for r in found} == {"GRN-501"}
    shares = workbench.assign_charge(
        session, kavita, invoice_id, 3, [str(r["id"]) for r in found], "value"
    )
    assert sum(s["amount"] for s in shares) == Decimal("5000.00")
    matching.match_invoice(session, setup.company, invoice_id)
    view = workbench.view(session, setup.company, invoice_id)
    freight = view["lines"][2]
    assert freight["matched"] == [] and freight["differences"] == []
    assert len(freight["charge_assignments"]) == 2
    with pytest.raises(workbench.WorkbenchError):  # an item line isn't a charge
        workbench.assign_charge(session, kavita, invoice_id, 1, [str(found[0]["id"])])


# ------------------------------------------------------------------ B4b


def test_lines_get_division_and_location(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    from app.services.matching import dimensions

    invoice_id = _ready(session, storage, setup, "A")  # rod and plates received at PUNE
    rows = dimensions.for_invoice(session, invoice_id)
    assert [
        (r["line_no"], r["location_code"], r["dimension_1_code"], r["source"]) for r in rows
    ] == [
        (1, "PUNE", "AUTO", "receipt"),
        (2, "PUNE", "AUTO", "receipt"),
    ]
    assert dimensions.warnings(session, invoice_id) == []

    kavita = _user(session, setup.company, "kavita@example.com")
    dimensions.set_line(session, kavita, invoice_id, 2,
                        {"location_code": "blr", "dimension_1_code": "PROJ"})  # fmt: skip
    matching.match_invoice(session, setup.company, invoice_id)  # a person's choice stays
    line2 = [r for r in dimensions.for_invoice(session, invoice_id) if r["line_no"] == 2]
    assert [(r["location_code"], r["source"]) for r in line2] == [("BLR", "manual")]
    with pytest.raises(dimensions.DimensionError):
        dimensions.set_line(session, kavita, invoice_id, 1, {"location_code": "MARS"})
    dimensions.set_line(session, kavita, invoice_id, 2, None)  # back to automatic
    line2 = [r for r in dimensions.for_invoice(session, invoice_id) if r["line_no"] == 2]
    assert [(r["location_code"], r["source"]) for r in line2] == [("PUNE", "receipt")]


def test_corrections_are_learned_per_vendor(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    from app.services.invoices import learning, review

    priya = _user(session, setup.company, "priya@example.com")
    for code in ("BC", "F", "G"):  # Pune Fasteners prints PCS; we call it NOS
        invoice_id = _invoice_id(session, _upload_and_read(session, storage, setup.company, code))
        review.correct_field(session, priya, invoice_id, "uom", "NOS", line_no=1, bank_key=KEY)
    vendor_id = session.execute(
        text("SELECT id FROM pay.vendor WHERE company_id = :c AND erp_no = 'SP-V002'"),
        {"c": setup.company.company_id},
    ).scalar_one()
    lessons = learning.for_vendor(session, vendor_id)["lessons"]
    assert [
        (x["field_name"], x["from_value"], x["to_value"], x["times_seen"]) for x in lessons
    ] == [("uom", "PCS", "NOS", 3)]

    fourth = _invoice_id(session, _upload_and_read(session, storage, setup.company, "X-RATE"))
    line = review.detail(session, setup.company, fourth)["lines"][0]
    assert line["values"]["uom"] == "NOS" and line["fields"]["uom"]["source"] == "learned"
    # undo: back to what was printed switches the lesson off
    review.correct_field(session, priya, fourth, "uom", "PCS", line_no=1, bank_key=KEY)
    lesson = learning.for_vendor(session, vendor_id)["lessons"][0]
    assert lesson["status"] == "off" and lesson["times_applied"] == 1


def test_unmatched_lines_take_the_vendor_default(
    session: Session, storage: LocalFolderStorage, setup: Setup
) -> None:
    from app.services.matching import dimensions

    invoice_id = _ready(session, storage, setup, "G")  # nuts already invoiced in BC: unmatched
    assert dimensions.warnings(session, invoice_id) == [
        "Line 1: no location or Division (set it, or a vendor default)"
    ]
    session.execute(
        text(
            "UPDATE pay.vendor SET default_location_code = 'PUNE', default_dimension_1_code = 'AUTO' "
            "WHERE company_id = :c AND erp_no = 'SP-V002'"
        ),
        {"c": setup.company.company_id},
    )
    matching.match_invoice(session, setup.company, invoice_id)
    rows = dimensions.for_invoice(session, invoice_id)
    assert [(r["location_code"], r["dimension_1_code"], r["source"]) for r in rows] == [
        ("PUNE", "AUTO", "vendor")
    ]
