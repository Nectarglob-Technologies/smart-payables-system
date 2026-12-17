"""Validation and exceptions against your local database (fake BC, fake AI, fake GST portal).

Uses the fixtures from test_invoices_db.py; everything is rolled back at the end.
Run with: scripts\\test.ps1 -Integration
"""

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.users import CompanyContext
from app.integrations.bank.fake import FakeBankVerifier
from app.integrations.gsp.fake import FakeGstPortal
from app.integrations.storage.local import LocalFolderStorage
from app.rules.service import seed_default_rules
from app.services.exceptions import service as exceptions
from app.services.invoices import review
from app.services.validation.service import validate_invoice
from tests.test_invoices_db import (  # noqa: F401 - fixtures
    KEY,
    _invoice_id,
    _upload_and_read,
    _user,
    company,
    connection,
    session,
    storage,
)

pytestmark = pytest.mark.db


def _submitted(
    session: Session, storage: LocalFolderStorage, company: CompanyContext, code: str
) -> uuid.UUID:
    seed_default_rules(session)  # routing: which team gets which exception
    invoice_id = _invoice_id(session, _upload_and_read(session, storage, company, code))
    review.submit(session, _user(session, company, "priya@example.com"), invoice_id)
    return invoice_id


def _validate(session: Session, company: CompanyContext, invoice_id: uuid.UUID) -> dict[str, Any]:
    return validate_invoice(session, company, invoice_id, gst_portal=FakeGstPortal())


def _open(session: Session, invoice_id: uuid.UUID) -> dict[str, Any]:
    rows = session.execute(
        text(
            "SELECT exception_type, assigned_role, severity, id FROM pay.invoice_exception "
            "WHERE invoice_id = :i AND status IN ('open', 'in_progress')"
        ),
        {"i": invoice_id},
    ).all()
    return {r.exception_type: r for r in rows}


def _status(session: Session, invoice_id: uuid.UUID) -> Any:
    return session.execute(
        text("SELECT status, payment_hold FROM pay.invoice WHERE id = :i"), {"i": invoice_id}
    ).one()


def test_clean_invoice_is_validated(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    invoice_id = _submitted(session, storage, company, "H")  # cartons at 5%
    # The sample is billed to 27AABCS1234K1ZG, which your local company owns (a GSTIN can
    # belong to only one company). Give the test company its own Pune registration and bill
    # the invoice to it, so every check can pass.
    registration_id = session.execute(
        text(
            "INSERT INTO pay.company_gst_registration (company_id, gstin, state_code) "
            "VALUES (:c, '27AAPCZ9999Q1ZF', '27') RETURNING id"
        ),
        {"c": company.company_id},
    ).scalar_one()
    session.execute(
        text("UPDATE pay.invoice SET buyer_gst_registration_id = :r WHERE id = :i"),
        {"r": registration_id, "i": invoice_id},
    )
    result = _validate(session, company, invoice_id)
    assert result["outcome"] in ("passed", "warnings"), result
    assert result["status"] == "validating"
    assert _open(session, invoice_id) == {}


def test_cancelled_gstin_goes_to_tax(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    invoice_id = _submitted(session, storage, company, "I")
    _validate(session, company, invoice_id)
    gst = _open(session, invoice_id)["gst"]
    assert (gst.assigned_role, gst.severity) == ("tax", "high")
    assert _status(session, invoice_id).status == "exception"
    neha = _user(session, company, "neha@example.com")
    with pytest.raises(exceptions.ExceptionError):
        exceptions.close(session, neha, gst.id, "waived", "")  # a reason is required (B3)
    with pytest.raises(exceptions.ExceptionError):  # a "resolved" reason can't waive
        exceptions.close(session, neha, gst.id, "waived", None, "GST_BC_CORRECTED")
    with pytest.raises(exceptions.ExceptionError):  # "Other" needs a note
        exceptions.close(session, neha, gst.id, "waived", " ", "OTHER")
    exceptions.close(
        session, neha, gst.id, "waived", "Accept the risk; ITC on hold", "GST_CREDIT_NOT_CLAIMED"
    )
    _validate(session, company, invoice_id)  # waived: not raised again
    assert "gst" not in _open(session, invoice_id)


def test_wrong_rate_and_reject(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    invoice_id = _submitted(session, storage, company, "X-RATE")
    _validate(session, company, invoice_id)
    message = session.execute(
        text(
            "SELECT message FROM pay.validation_result WHERE invoice_id = :i AND check_code = 'line_rate'"
        ),
        {"i": invoice_id},
    ).scalar_one()
    assert "12%" in message and "18%" in message
    ravi = _user(session, company, "ravi@example.com")
    gst = _open(session, invoice_id)["gst"]
    with pytest.raises(exceptions.ExceptionError) as denied:
        exceptions.reject_invoice(session, ravi, gst.id, "no")
    assert denied.value.status_code == 403
    exceptions.reject_invoice(
        session, _user(session, company, "neha@example.com"), gst.id, "Vendor to reissue at 18%"
    )
    assert _status(session, invoice_id).status == "rejected"
    assert _open(session, invoice_id) == {}


def test_near_duplicate_decided_not_duplicate(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    first = _submitted(session, storage, company, "BC")
    session.execute(
        text("UPDATE pay.invoice SET created_at = created_at - interval '1 hour' WHERE id = :i"),
        {"i": first},
    )
    second = _submitted(session, storage, company, "X-NEARDUP")
    _validate(session, company, second)
    dup = _open(session, second)["duplicate"]
    assert dup.assigned_role == "ap_manager"
    kavita = _user(session, company, "kavita@example.com")
    candidate = exceptions.detail(session, kavita, dup.id)["duplicates"][0]
    assert float(candidate["score"]) == 0.95
    exceptions.decide_duplicate(
        session, kavita, dup.id, candidate["id"], "not_duplicate", "Separate delivery"
    )
    _validate(session, company, second)  # decided pair is not flagged again
    assert "duplicate" not in _open(session, second)


def test_exact_duplicate_confirmed(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    seed_default_rules(session)
    _upload_and_read(session, storage, company, "A")
    copy = _invoice_id(session, _upload_and_read(session, storage, company, "X-DUP"))
    dup = _open(session, copy)["duplicate"]
    kavita = _user(session, company, "kavita@example.com")
    candidate = exceptions.detail(session, kavita, dup.id)["duplicates"][0]
    with pytest.raises(exceptions.ExceptionError, match="can't be kept"):
        exceptions.decide_duplicate(session, kavita, dup.id, candidate["id"], "not_duplicate", None)
    exceptions.decide_duplicate(
        session, kavita, dup.id, candidate["id"], "duplicate", "Resent copy"
    )
    assert _status(session, copy).status == "duplicate" and _open(session, copy) == {}


def test_bank_change_is_held_and_rejected_as_fraud(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    invoice_id = _submitted(session, storage, company, "X-BANK")
    _validate(session, company, invoice_id)
    bank = _open(session, invoice_id)["bank_change"]
    assert (bank.assigned_role, bank.severity) == ("vendor_master", "critical")
    assert _status(session, invoice_id).payment_hold is True

    rahul = _user(session, company, "rahul@example.com")
    with pytest.raises(exceptions.ExceptionError, match="isn't the account"):
        exceptions.verify_bank(
            session,
            rahul,
            bank.id,
            "12345",
            "SPTB0000999",
            verifier=FakeBankVerifier(),
            bank_key=KEY,
        )
    check = exceptions.verify_bank(
        session,
        rahul,
        bank.id,
        "99887766554433",
        "SPTB0000999",
        verifier=FakeBankVerifier(),
        bank_key=KEY,
    )
    assert check["name_at_bank"] == "R K ENTERPRISES" and not check["looks_genuine"]
    with pytest.raises(exceptions.ExceptionError, match="No successful bank verification"):
        exceptions.decide_bank(session, rahul, bank.id, "genuine", "bank_verification", None)
    with pytest.raises(exceptions.ExceptionError) as denied:
        exceptions.decide_bank(
            session, _user(session, company, "kavita@example.com"), bank.id, "fraud", None, "x"
        )
    assert denied.value.status_code == 403
    exceptions.decide_bank(
        session, rahul, bank.id, "fraud", None, "Account belongs to R K Enterprises"
    )
    assert _status(session, invoice_id).status == "rejected"


def test_fixed_data_closes_the_exception_by_itself(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    invoice_id = _submitted(session, storage, company, "E")
    priya, kavita = (
        _user(session, company, "priya@example.com"),
        _user(session, company, "kavita@example.com"),
    )
    review.send_back(session, kavita, invoice_id, "test")
    review.correct_field(session, priya, invoice_id, "grand_total", "17,500.00", bank_key=KEY)
    review.submit(session, priya, invoice_id)
    _validate(session, company, invoice_id)
    assert "other" in _open(session, invoice_id)  # totals don't add up

    review.send_back(session, kavita, invoice_id, "fix total")
    review.correct_field(session, priya, invoice_id, "grand_total", "17,110.00", bank_key=KEY)
    review.submit(session, priya, invoice_id)
    _validate(session, company, invoice_id)
    assert "other" not in _open(session, invoice_id)
    code = session.execute(
        text(
            "SELECT resolution_code FROM pay.invoice_exception WHERE invoice_id = :i AND exception_type = 'other'"
        ),
        {"i": invoice_id},
    ).scalar_one()
    assert code == "auto_cleared"


# ------------------------------------------------------------------ B3


def test_po_and_date_problems_go_to_their_teams(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    """Another vendor's PO -> Purchase; a future date -> Accounts (AP manager)."""
    wrong_po = _submitted(session, storage, company, "H")  # Shree Packaging
    session.execute(
        text("UPDATE pay.invoice SET po_reference = 'PO-1002' WHERE id = :i"), {"i": wrong_po}
    )
    _validate(session, company, wrong_po)
    po = _open(session, wrong_po)["po_problem"]
    assert po.assigned_role == "purchase"

    future = _submitted(session, storage, company, "E")
    session.execute(
        text("UPDATE pay.invoice SET invoice_date = current_date + 10 WHERE id = :i"),
        {"i": future},
    )
    _validate(session, company, future)
    assert _open(session, future)["invoice_date"].assigned_role == "ap_manager"

    # the vendor may bill without a PO: no PO printed is fine then
    session.execute(
        text(
            "UPDATE pay.vendor SET no_po_needed = true WHERE company_id = :c AND erp_no = 'SP-V004'"
        ),
        {"c": company.company_id},
    )
    session.execute(
        text("UPDATE pay.invoice SET po_reference = NULL WHERE id = :i"), {"i": wrong_po}
    )
    _validate(session, company, wrong_po)
    assert "po_problem" not in _open(session, wrong_po)  # closed by itself


def test_pass_on_close_with_reason_and_ageing(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    from app.services.exceptions import ageing

    invoice_id = _submitted(session, storage, company, "E")
    session.execute(
        text("UPDATE pay.invoice SET po_reference = 'PO-9999' WHERE id = :i"), {"i": invoice_id}
    )
    _validate(session, company, invoice_id)
    exc = _open(session, invoice_id)["po_problem"]
    anita = _user(session, company, "anita@example.com")
    ravi = _user(session, company, "ravi@example.com")
    kavita = _user(session, company, "kavita@example.com")
    detail = exceptions.detail(session, anita, exc.id)
    assert "PO_RAISED" in [r["code"] for r in detail["reasons"]]
    with pytest.raises(exceptions.ExceptionError):  # Kavita isn't in Stores
        exceptions.reassign(session, anita, exc.id, "stores", kavita.id, None)
    exceptions.reassign(session, anita, exc.id, "stores", ravi.id, "Was it received?")
    history = exceptions.detail(session, ravi, exc.id)["history"]
    assert [h["team_label"] for h in history] == ["Purchase", "Stores"]
    assert history[-1]["user_name"] and history[-1]["note"] == "Was it received?"

    report = ageing.report(session, company, "open")
    row = next(r for r in report["rows"] if r["id"] == exc.id)
    assert row["team"] == "Stores" and row["bucket"] == "0-2 days"
    assert set(row["held_hours"]) == {"Purchase", "Stores"}

    with pytest.raises(exceptions.ExceptionError):  # a reason is required
        exceptions.close(session, ravi, exc.id, "resolved", None)
    exceptions.close(session, ravi, exc.id, "resolved", None, "PO_RAISED")
    closed = ageing.report(session, company, "closed", 30)
    row = next(r for r in closed["rows"] if r["id"] == exc.id)
    assert row["reason"] == "PO raised or corrected in BC"
    assert any(g["name"] == row["reason"] for g in closed["by_reason"])


# ------------------------------------------------------------------ B4a


def test_import_needs_its_bill_of_entry(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    from app.services.invoices import customs

    seed_default_rules(session)
    invoice_id = _invoice_id(session, _upload_and_read(session, storage, company, "IMP"))
    priya = _user(session, company, "priya@example.com")
    with pytest.raises(review.ReviewError):  # billed in USD: the exchange rate is needed
        review.submit(session, priya, invoice_id)
    review.correct_field(session, priya, invoice_id, "exchange_rate", "84.25", bank_key=KEY)
    review.submit(session, priya, invoice_id)
    _validate(session, company, invoice_id)
    assert set(_open(session, invoice_id)) == {"gst"}  # the Bill of Entry is missing

    neha = _user(session, company, "neha@example.com")
    customs.save(
        session,
        neha,
        invoice_id,
        {"boe_no": "4471901", "boe_date": "2026-11-19", "port_code": "INNSA1",
         "assessable_value": "177000", "basic_customs_duty": "17700",
         "social_welfare_surcharge": "1770", "igst_paid": "35395"},
    )  # fmt: skip
    _validate(session, company, invoice_id)
    assert _open(session, invoice_id) == {}
    assert _status(session, invoice_id).status == "validating"


def test_transporter_freight_is_reverse_charge_and_handwritten_is_flagged(
    session: Session, storage: LocalFolderStorage, company: CompanyContext
) -> None:
    freight = _submitted(session, storage, company, "RCM")
    _validate(session, company, freight)
    row = session.execute(
        text("SELECT reverse_charge, rcm_tax_amount FROM pay.invoice WHERE id = :i"),
        {"i": freight},
    ).one()
    assert row.reverse_charge and row.rcm_tax_amount == 400  # GTA 5% of Rs 8,000
    outcome = session.execute(
        text(
            "SELECT outcome FROM pay.validation_result WHERE invoice_id = :i "
            "AND check_code = 'reverse_charge'"
        ),
        {"i": freight},
    ).scalar_one()
    assert outcome == "pass"

    handwritten = _invoice_id(session, _upload_and_read(session, storage, company, "HW"))
    detail = review.detail(session, company, handwritten)
    assert detail["is_handwritten"]
    assert any("Handwritten" in c["message"] for c in detail["checks"])
