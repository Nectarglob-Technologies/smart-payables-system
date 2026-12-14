"""Quick checks on the review screen (no database: rows are simple objects)."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from app.services.invoices.review import checks

TODAY = date(2026, 12, 5)


def invoice(**changes: Any) -> SimpleNamespace:
    base = dict(
        invoice_no="INV/2026/778", invoice_date=date(2026, 11, 12), due_date=date(2026, 12, 12),
        grand_total=Decimal("127440.00"), taxable_amount=Decimal("108000.00"),
        cgst_amount=Decimal(0), sgst_amount=Decimal(0), igst_amount=Decimal("19440.00"),
        cess_amount=Decimal(0), round_off=Decimal(0), vendor_id="v", vendor_gstin="24AAACA5678M1ZD",
        buyer_gst_registration_id="b", supply_type="inter_state",
    )  # fmt: skip
    return SimpleNamespace(**(base | changes))


def line(no: int, qty: str, price: str, taxable: str) -> SimpleNamespace:
    return SimpleNamespace(line_no=no, qty=Decimal(qty), unit_price=Decimal(price),
                           taxable_amount=Decimal(taxable), description="x")  # fmt: skip


LINES = [line(1, "1000", "60", "60000"), line(2, "40", "1200", "48000")]


def messages(
    inv: SimpleNamespace, lines: list[Any] = LINES, fields: list[Any] | None = None
) -> list[str]:
    return [c.level + ": " + c.message for c in checks(inv, lines, fields or [], TODAY)]


def test_clean_invoice_has_no_findings() -> None:
    assert messages(invoice()) == []


def test_missing_values_are_errors() -> None:
    found = messages(invoice(invoice_no=None, invoice_date=None, grand_total=Decimal(0)))
    assert sum(m.startswith("error") for m in found) == 3


def test_totals_and_lines_must_add_up() -> None:
    found = messages(invoice(grand_total=Decimal("130000.00")))
    assert any("grand total" in m for m in found)
    found = messages(invoice(), [line(1, "1000", "60", "60000")])
    assert any("Lines add up to 60000" in m for m in found)
    found = messages(invoice(), [line(1, "1000", "62", "60000"), line(2, "40", "1200", "48000")])
    assert any("qty x rate" in m for m in found)


def test_wrong_tax_type() -> None:
    found = messages(invoice(supply_type="intra_state"))
    assert any("CGST + SGST, not IGST" in m for m in found)


def test_vendor_and_gstin_warnings() -> None:
    found = messages(
        invoice(vendor_id=None, vendor_gstin="24AAACA5678M1Z9", buyer_gst_registration_id=None)
    )
    assert any("Vendor not found" in m for m in found)
    assert any("check digit" in m for m in found)
    assert any("Buyer GSTIN" in m for m in found)


def test_future_date_and_low_confidence() -> None:
    field = SimpleNamespace(corrected_value=None, confidence=Decimal("0.55"))
    found = messages(invoice(invoice_date=date(2027, 1, 1), due_date=None), fields=[field])
    assert any("future" in m for m in found)
    assert any(m.startswith("info: 1 value") for m in found)
