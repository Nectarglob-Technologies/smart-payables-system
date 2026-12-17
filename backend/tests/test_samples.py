"""The sample invoice PDFs: valid files, amounts that add up, stable bytes."""

from decimal import Decimal

import pytest

from app.integrations.bc.fake import ORDERS, VENDORS
from app.samples.invoices import SAMPLES, line_amounts, money, render, sample_in, totals
from app.services.bc_sync.mapping import gstin_problem


@pytest.mark.parametrize("code", list(SAMPLES))
def test_sample_pdf_is_valid_and_marked(code: str) -> None:
    pdf = render(SAMPLES[code]).pdf
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    assert b"startxref" in pdf and b"/Type /Catalog" in pdf
    assert sample_in(pdf) is SAMPLES[code]
    assert render(SAMPLES[code]).pdf == pdf  # same bytes every time


@pytest.mark.parametrize("code", list(SAMPLES))
def test_amounts_add_up(code: str) -> None:
    sample = SAMPLES[code]
    t = totals(sample)
    lines = [line_amounts(sample, line) for line in sample.lines]
    assert sum((a.taxable for a in lines), Decimal(0)) == t.taxable
    assert t.taxable + t.cgst + t.sgst + t.igst + t.round_off == t.grand_total
    if sample.is_import or sample.reverse_charge:
        assert t.cgst == t.sgst == t.igst == 0  # B4: no GST on the invoice
    else:
        assert (t.cgst == 0) != (t.igst == 0)  # either CGST+SGST or IGST


def test_worked_example_total() -> None:
    assert totals(SAMPLES["A"]).grand_total == Decimal("127440")


def test_samples_use_real_fake_bc_data() -> None:
    vendors = {v[0] for v in VENDORS}
    orders = {o[0] for o in ORDERS}
    for sample in SAMPLES.values():
        assert sample.vendor_no in vendors
        assert gstin_problem(sample.buyer_gstin) is None
        for po in filter(None, (p.strip() for p in sample.po_reference.split(","))):
            assert po in orders, (sample.code, po)


def test_indian_money_format() -> None:
    assert money(Decimal("127440")) == "1,27,440.00"
    assert money(Decimal("1234567.5")) == "12,34,567.50"
    assert money(Decimal("999")) == "999.00"
    assert money(Decimal("-1500")) == "-1,500.00"
