"""GSTR-2B reconciliation and MSME deadlines: pure logic, no database."""

from datetime import date
from decimal import Decimal

from app.services.escalation import chain_for, escalated_roles
from app.services.itc import reconcile as rc
from app.services.msme import service as msme

D = Decimal


def _book(no: str, gstin: str = "27AADCP4321Q1Z3", tax: str = "180.00") -> rc.BookInvoice:
    return rc.BookInvoice(no, gstin, no, date(2026, 11, 10), D("1000.00"), D(tax))


def _entry(
    no: str, gstin: str = "27AADCP4321Q1Z3", tax: str = "180.00", **kw: object
) -> rc.PortalEntry:
    day = kw.pop("day", date(2026, 11, 10))
    return rc.PortalEntry("e-" + no, gstin, no, day, D("1000.00"), D(tax), **kw)  # type: ignore[arg-type]


def _statuses(results: list[rc.Result]) -> dict[str, str]:
    return {(r.invoice.id if r.invoice else r.entry.id): r.status for r in results}  # type: ignore[union-attr]


def test_matched_with_ocr_and_separator_differences() -> None:
    res = rc.reconcile([_book("PF/26-27/1l87")], [_entry("PF-26-27-1187")])
    assert _statuses(res) == {"PF/26-27/1l87": "matched"}
    assert res[0].ims_suggestion == "accept"


def test_amount_within_one_rupee_is_matched_beyond_is_a_mismatch() -> None:
    assert rc.reconcile([_book("A")], [_entry("A", tax="180.90")])[0].status == "matched"
    res = rc.reconcile([_book("A")], [_entry("A", tax="90.00")])[0]
    assert (res.status, res.tax_difference, res.ims_suggestion) == (
        "amount_mismatch",
        D("90.00"),
        "pending",
    )


def test_date_mismatch_and_itc_unavailable() -> None:
    assert rc.reconcile([_book("A")], [_entry("A", day=date(2026, 11, 12))])[0].status == (
        "date_mismatch"
    )
    res = rc.reconcile(
        [_book("A")], [_entry("A", itc_available=False, itc_unavailable_reason="POS")]
    )[0]
    assert (res.status, res.details["reason"]) == ("itc_unavailable", "POS")


def test_missing_both_ways_and_other_gstin_of_same_pan() -> None:
    books = [_book("A"), _book("B"), _book("C")]
    entries = [_entry("A"), _entry("B", gstin="29AADCP4321Q1Z1"), _entry("Z")]
    assert _statuses(rc.reconcile(books, entries)) == {
        "A": "matched",
        "B": "gstin_mismatch",
        "C": "missing_in_2b",
        "e-Z": "missing_in_books",
    }


def test_same_number_next_financial_year_is_not_a_match() -> None:
    entry = _entry("A", day=date(2027, 4, 2))
    assert _statuses(rc.reconcile([_book("A")], [entry])) == {
        "A": "missing_in_2b",
        "e-A": "missing_in_books",
    }


def test_itc_status_follows_the_tax_decision() -> None:
    assert rc.itc_status("amount_mismatch", None) == "mismatch"
    assert rc.itc_status("amount_mismatch", "accept_2b") == "matched"
    assert rc.itc_status("missing_in_2b", "not_eligible") == "not_eligible"
    assert rc.itc_status("date_mismatch", None) == "matched"


def test_msme_cover_and_pay_by_date() -> None:
    assert msme.covered("micro", "manufacturing", "UDYAM-X")
    assert msme.covered("small", None, "UDYAM-X")
    assert not msme.covered("micro", "trading", "UDYAM-X")  # traders are excluded
    assert not msme.covered("medium", "manufacturing", "UDYAM-X")
    assert not msme.covered("micro", "services", None)  # not registered on Udyam
    accepted = date(2026, 11, 20)
    assert msme.pay_by(accepted, True, 30) == date(2026, 12, 20)
    assert msme.pay_by(accepted, True, 60) == date(2027, 1, 4)  # never more than 45 days
    assert msme.pay_by(accepted, True, None) == date(2027, 1, 4)
    assert msme.pay_by(accepted, False, 30) == date(2026, 12, 5)  # no agreement: 15 days


def test_escalation_chain() -> None:
    assert chain_for("tax") == ("ap_manager", "finance_head")
    assert chain_for("ap_manager") == ("finance_head",)
    assert chain_for("finance_head") == ()
    assert escalated_roles("stores", 1) == ("ap_manager",)
    assert escalated_roles("stores", 0) == ()
