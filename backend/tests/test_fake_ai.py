"""The fake extractor returns a consistent worked example."""

from decimal import Decimal

import pytest

from app.ai.fake import FakeInvoiceExtractor


def test_fake_invoice_adds_up() -> None:
    inv = FakeInvoiceExtractor().extract(b"%PDF", filename="INV_778.pdf")
    assert sum((line.taxable_amount for line in inv.lines), Decimal(0)) == inv.taxable_amount
    assert sum((line.igst_amount for line in inv.lines), Decimal(0)) == inv.igst_amount
    assert inv.taxable_amount + inv.igst_amount == inv.grand_total
    assert inv.provider == "fake"


def test_fake_refuses_empty_file() -> None:
    with pytest.raises(ValueError):
        FakeInvoiceExtractor().extract(b"", filename="x.pdf")
