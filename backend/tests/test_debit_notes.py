"""Debit note numbers, GST split, lines and the PDF (no database)."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from app.services.approvals.debit_notes import financial_year, line_from_variance, split_gst
from app.services.approvals.pdf import render_debit_note

D = Decimal


def test_financial_year_runs_april_to_march() -> None:
    assert financial_year(date(2026, 12, 7)) == "26-27"
    assert financial_year(date(2027, 3, 31)) == "26-27"
    assert financial_year(date(2027, 4, 1)) == "27-28"


def test_gst_split_follows_the_invoice() -> None:
    assert split_gst(D("500.00"), D(18), intra_state=True) == (D("45.00"), D("45.00"), D("0.00"))
    assert split_gst(D("500.00"), D(18), intra_state=False) == (D("0.00"), D("0.00"), D("90.00"))


def test_price_difference_line() -> None:
    v = SimpleNamespace(variance_type="price", actual_value=D("12.5"), expected_value=D("12"),
                        variance_amount=D("500"), description="Hex bolt M10", unit_price=D("12.5"))  # fmt: skip
    line = line_from_variance(v)
    assert (
        line["qty"] == D(1000)
        and line["unit_price"] == D("0.5")
        and "billed 12.5" in line["description"]
    )


def test_quantity_line() -> None:
    v = SimpleNamespace(variance_type="quantity", actual_value=D(500), expected_value=D(0),
                        variance_amount=D(2500), description="Hex nut M10", unit_price=D(5))  # fmt: skip
    assert line_from_variance(v)["qty"] == D(500)


def test_pdf_renders() -> None:
    note = {
        "company_name": "Smart Payables Test Co", "buyer_gstin": "27AABCS1234K1ZG", "debit_note_no": "DN/26-27/0001",
        "debit_note_date": date(2026, 12, 7), "invoice_no": "PF/26-27/1163", "invoice_date": date(2026, 11, 15),
        "status": "approved", "vendor_name": "Pune Fasteners Pvt Ltd", "vendor_no": "SP-V002",
        "vendor_gstin": "27AADCP4321Q1Z3", "taxable_amount": D(500), "cgst_amount": D(45), "sgst_amount": D(45),
        "igst_amount": D(0), "total_amount": D(590), "reason_summary": "Against invoice PF/26-27/1163: price difference",
        "lines": [{"line_no": 1, "description": "Price difference on Hex bolt M10", "taxable_amount": D(500),
                   "gst_rate": D(18), "cgst_amount": D(45), "sgst_amount": D(45), "igst_amount": D(0),
                   "line_total": D(590)}],
    }  # fmt: skip
    pdf = render_debit_note(note)
    assert pdf.startswith(b"%PDF") and b"DN/26-27/0001" in pdf and b"590.00" in pdf
