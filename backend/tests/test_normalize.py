"""Text as printed on invoices -> clean values."""

from datetime import date
from decimal import Decimal

import pytest

from app.services.invoices import normalize as n


@pytest.mark.parametrize(
    "text",
    ["12-11-2026", "12/11/2026", "12.11.2026", "2026-11-12", "12 Nov 2026", "12-Nov-26",
     "12th Nov 2026", "Nov 12, 2026", "12-November-2026", "12/11/26"],
)  # fmt: skip
def test_dates_are_read_day_first(text: str) -> None:
    assert n.parse_date(text) == date(2026, 11, 12)


@pytest.mark.parametrize("text", ["", None, "31/31/2026", "tomorrow", "2026"])
def test_bad_dates_are_none(text: str | None) -> None:
    assert n.parse_date(text) is None


@pytest.mark.parametrize(
    ("text", "value"),
    [("1,27,440.00", "127440.00"), ("Rs. 1,27,440", "127440.00"), ("INR 500/-", "500.00"),
     ("₹ 12.5", "12.50"), ("(250.00)", "-250.00"), ("0.004", "0.00"), (" 1 000 ", "1000.00")],
)  # fmt: skip
def test_money(text: str, value: str) -> None:
    assert n.parse_money(text) == Decimal(value)


@pytest.mark.parametrize("text", [None, "", "abc", "12..5", "NaN"])
def test_bad_money_is_none(text: str | None) -> None:
    assert n.parse_money(text) is None


def test_other_values() -> None:
    assert n.parse_percent("18%") == Decimal(18)
    assert n.parse_number("1,000") == Decimal(1000)
    assert n.clean_code(" 27aadcp 4321q1z3 ") == "27AADCP4321Q1Z3"
    assert n.digits("A/c 5010-0012 3490 87") == "50100012349087"
    assert n.state_code("27-Maharashtra") == "27"
    assert n.state_code("Maharashtra (27)") == "27"
    assert n.po_numbers("PO-1002, PO-1003 & po-1004") == ["PO-1002", "PO-1003", "PO-1004"]
    assert n.mask_account("99887766554433") == "XXXXXXXXXX4433"
    assert n.clean("  a   b ") == "a b" and n.clean("   ") is None
