"""The fake extractor reads the sample invoices exactly as printed."""

from decimal import Decimal

import pytest

from app.ai.fake import FakeInvoiceExtractor
from app.samples.invoices import SAMPLES, printed_header, render
from app.services.invoices.normalize import parse_money

fake = FakeInvoiceExtractor()


def test_reads_the_worked_example() -> None:
    inv = fake.extract(render(SAMPLES["A"]).pdf, filename="A.pdf")
    assert inv.document_kind == "invoice" and inv.provider == "fake"
    assert inv.get("invoice_no").value == "INV/2026/778"
    assert inv.get("grand_total").value == "1,27,440.00"
    assert inv.get("igst_amount").value == "19,440.00"
    assert inv.get("invoice_date").box is not None  # position on the page, for highlighting
    assert len(inv.lines) == 2 and inv.lines[0].get("qty").value == "1,000"
    assert inv.confidence >= 0.9


@pytest.mark.parametrize("code", [c for c, s in SAMPLES.items() if s.is_invoice and not s.misread])
def test_every_sample_is_read_as_printed(code: str) -> None:
    sample = SAMPLES[code]
    inv = fake.extract(render(sample).pdf, filename=sample.filename)
    for name, value in printed_header(sample).items():
        if name not in sample.missing:
            assert inv.get(name).value == value, name
    line_total = sum(
        (parse_money(line.get("taxable_amount").value) or Decimal(0) for line in inv.lines),
        Decimal(0),
    )
    assert line_total == parse_money(inv.get("taxable_amount").value)


def test_poor_scan_is_read_badly_on_purpose() -> None:
    inv = fake.extract(render(SAMPLES["X-LOW"]).pdf, filename="scan.pdf")
    assert inv.get("invoice_date").value is None
    assert inv.get("vendor_gstin").value == "27AADCP4321Q1Z8"  # wrong check digit
    assert inv.confidence < 0.7


def test_quotation_is_not_an_invoice() -> None:
    assert (
        fake.extract(render(SAMPLES["X-QUOTE"]).pdf, filename="q.pdf").document_kind
        == "not_an_invoice"
    )


def test_unknown_file_gives_an_empty_result() -> None:
    inv = fake.extract(b"%PDF-1.4 something else", filename="other.pdf")
    assert inv.fields == {} and inv.lines == [] and inv.confidence == 0


def test_fake_refuses_empty_file() -> None:
    with pytest.raises(ValueError):
        fake.extract(b"", filename="x.pdf")
