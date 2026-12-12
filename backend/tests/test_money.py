"""Money helpers, checked against the worked example in the docs."""

from decimal import Decimal

import pytest

from app.core.money import gst_amount, to_money, to_paise


def test_worked_example_invoice_igst() -> None:
    assert gst_amount("122000", "18") == Decimal("21960.00")


def test_worked_example_debit_note() -> None:
    taxable = to_money("2000") + to_money("12000")
    tax = gst_amount(taxable, "18")
    assert (taxable, tax, taxable + tax) == (
        Decimal("14000.00"),
        Decimal("2520.00"),
        Decimal("16520.00"),
    )
    assert to_money("143960") - (taxable + tax) == Decimal("127440.00")


def test_rounds_half_up_to_paise() -> None:
    assert to_money("10.005") == Decimal("10.01")
    assert to_money("10.004") == Decimal("10.00")


def test_rejects_float() -> None:
    with pytest.raises(TypeError):
        to_money(0.1)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        gst_amount("100", 18.0)  # type: ignore[arg-type]


def test_to_paise() -> None:
    assert to_paise("21960.50") == 2196050
