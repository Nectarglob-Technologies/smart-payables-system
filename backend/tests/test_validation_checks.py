"""Validation checks as pure functions (no database)."""

import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.integrations.gsp.base import GstinInfo
from app.services.validation import checks as c

D = Decimal
APEX = "24AAACA5678M1ZD"
PUNE = "27AABCS1234K1ZG"
RATES = {
    "7214": [(date(2017, 7, 1), None, D(18))],
    "481910": [(date(2017, 7, 1), date(2025, 9, 21), D(12)), (date(2025, 9, 22), None, D(5))],
}


def invoice(**changes: Any) -> SimpleNamespace:
    base = dict(
        vendor_gstin=APEX, buyer_gstin=PUNE, buyer_gst_registration_id=uuid.uuid4(),
        place_of_supply_state="27", invoice_date=date(2026, 11, 12), taxable_amount=D("60000"),
        cgst_amount=D(0), sgst_amount=D(0), igst_amount=D("10800"), cess_amount=D(0), round_off=D(0),
        grand_total=D("70800"), irn=None,
    )  # fmt: skip
    return SimpleNamespace(**(base | changes))


def line(
    no: int = 1, hsn: str = "7214", rate: str = "18", taxable: str = "60000", igst: str = "10800"
) -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), line_no=no, hsn_sac_code=hsn, gst_rate=D(rate), taxable_amount=D(taxable),
                           cgst_amount=D(0), sgst_amount=D(0), igst_amount=D(igst))  # fmt: skip


VENDOR = c.VendorFacts(
    uuid.uuid4(), "SP-V001", "Apex Steel Supplies", "AAACA5678M", frozenset({APEX})
)
ACTIVE = GstinInfo(APEX, "active", "APEX STEEL SUPPLIES", "Apex Steel Supplies", state_code="24")


def run(inv: SimpleNamespace | None = None, lines: list[Any] | None = None, vendor: c.VendorFacts | None = VENDOR,
        info: GstinInfo | None = ACTIVE) -> dict[str, c.Result]:  # fmt: skip
    facts = c.GstFacts(
        inv or invoice(), lines if lines is not None else [line()], vendor, info, RATES
    )
    return {r.check_code: r for r in c.gst_checks(facts)}


def test_clean_invoice_passes_everything() -> None:
    results = run()
    assert {r.outcome for r in results.values()} == {"pass"}, [
        r for r in results.values() if r.outcome != "pass"
    ]


def test_cancelled_gstin_fails() -> None:
    info = GstinInfo(APEX, "cancelled", "APEX STEEL SUPPLIES", cancellation_date=date(2026, 10, 31))
    r = run(info=info)["gstin_status"]
    assert r.outcome == "fail" and r.exception_type == "gst" and "31-10-2026" in r.message


def test_gstin_of_another_vendor_or_pan_fails() -> None:
    assert (
        run(
            vendor=c.VendorFacts(
                VENDOR.id, "SP-V001", "Apex", "AAACA5678M", frozenset({"24AAKCS1357P1ZV"})
            )
        )["gstin_vendor"].outcome
        == "fail"
    )
    assert (
        run(vendor=c.VendorFacts(VENDOR.id, "SP-V001", "Apex", "AAKCS1357P", frozenset()))[
            "gstin_vendor"
        ].outcome
        == "fail"
    )


def test_unknown_vendor_and_missing_gstin() -> None:
    assert run(vendor=None)["vendor_known"].exception_type == "vendor_unknown"
    assert run(invoice(vendor_gstin=None))["gstin_present"].outcome == "fail"
    assert run(invoice(vendor_gstin="24AAACA5678M1Z9"))["gstin_format"].outcome == "fail"


def test_buyer_not_ours() -> None:
    assert run(invoice(buyer_gst_registration_id=None))["buyer_gstin"].outcome == "fail"


def test_tax_type_follows_place_of_supply() -> None:
    wrong = invoice(cgst_amount=D(5400), sgst_amount=D(5400), igst_amount=D(0))
    assert run(wrong, [line(igst="0")])["tax_type"].outcome == "fail"
    same_state = invoice(
        vendor_gstin="27AADCP4321Q1Z3", cgst_amount=D(5400), sgst_amount=D(5400), igst_amount=D(0)
    )
    vendor = c.VendorFacts(
        uuid.uuid4(), "SP-V002", "Pune Fasteners", "AADCP4321Q", frozenset({"27AADCP4321Q1Z3"})
    )
    assert run(same_state, [], vendor, None)["tax_type"].outcome == "pass"


@pytest.mark.parametrize(
    ("on", "rate", "outcome"),
    [(date(2026, 11, 17), "5", "pass"), (date(2026, 11, 17), "18", "fail"),
     (date(2025, 9, 1), "12", "pass"), (date(2025, 9, 22), "12", "fail")],
)  # fmt: skip
def test_carton_rate_depends_on_the_invoice_date(on: date, rate: str, outcome: str) -> None:
    tax = str(D("36000") * D(rate) / 100)
    inv = invoice(
        invoice_date=on,
        taxable_amount=D("36000"),
        igst_amount=D(tax),
        grand_total=D("36000") + D(tax),
    )
    results = [r for r in c.gst_checks(c.GstFacts(inv, [line(hsn="48191010", rate=rate, taxable="36000", igst=tax)],
                                                  VENDOR, ACTIVE, RATES)) if r.check_code == "line_rate"]  # fmt: skip
    assert results[0].outcome == outcome


def test_rate_lookup_uses_the_longest_code() -> None:
    assert c.rate_for("48191010", date(2026, 1, 1), RATES) == ("481910", D(5))
    assert c.rate_for("9999", date(2026, 1, 1), RATES) is None


def test_totals_must_add_up() -> None:
    assert run(invoice(grand_total=D("71000")))["totals"].outcome == "fail"


def test_e_invoice_warning() -> None:
    info = GstinInfo(APEX, "active", "APEX STEEL SUPPLIES", e_invoice_enabled=True)
    assert run(info=info)["irn"].outcome == "warn"


def key(no: str, day: int, total: str) -> c.InvoiceKey:
    return c.InvoiceKey(uuid.uuid4(), no, date(2026, 11, day), D(total))


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [(key("PF/26-27/1151", 13, "11328"), key("PF/26-27/1150", 13, "11328"), 0.95),
     (key("PF-26-27-1187", 20, "1416"), key("PF/26-27/1l87", 20, "1416"), 1.0),
     (key("X-1", 13, "500"), key("Y-99", 16, "500"), 0.8),
     (key("PF/26-27/1163", 15, "14750"), key("PF/26-27/1170", 16, "2950"), 0.0)],
)  # fmt: skip
def test_duplicate_score(a: c.InvoiceKey, b: c.InvoiceKey, expected: float) -> None:
    assert c.duplicate_score(a, b)[0] == expected


def test_name_similarity_ignores_company_suffixes() -> None:
    assert c.name_similarity("APEX STEEL SUPPLIES PVT LTD", "Apex Steel Supplies") == 1.0
    assert c.name_similarity("R K ENTERPRISES", "Apex Steel Supplies") < 0.6


def test_numbering_restarts_in_april_are_not_duplicates() -> None:
    """A9: many vendors start at 1 again on 1 April; the same number is only a duplicate
    within one financial year."""
    last_year = c.InvoiceKey(uuid.uuid4(), "INV/0001", date(2026, 4, 3), Decimal("5000"))
    this_year = c.InvoiceKey(uuid.uuid4(), "INV-0001", date(2027, 4, 2), Decimal("7200"))
    assert c.duplicate_score(this_year, last_year)[0] == 0.0
    same_year = c.InvoiceKey(uuid.uuid4(), "inv 0001", date(2026, 9, 1), Decimal("7200"))
    assert c.duplicate_score(same_year, last_year)[0] == 1.0
    assert c.fiscal_year(date(2027, 3, 31)) == 2026 and c.fiscal_year(date(2027, 4, 1)) == 2027


def test_monthly_bills_with_the_same_amount_are_not_duplicates() -> None:
    """Rent, AMC: similar numbers, same amount, a month apart."""
    october = c.InvoiceKey(uuid.uuid4(), "RENT/26-27/007", date(2026, 10, 1), Decimal("50000"))
    november = c.InvoiceKey(uuid.uuid4(), "RENT/26-27/008", date(2026, 11, 1), Decimal("50000"))
    assert c.duplicate_score(november, october)[0] == 0.0
    resent = c.InvoiceKey(uuid.uuid4(), "RENT-26-27-0O7", date(2026, 10, 3), Decimal("50000"))
    assert c.duplicate_score(resent, october)[0] >= c.DUPLICATE_THRESHOLD
