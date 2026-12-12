"""Money helpers. Every amount is a Decimal rounded to paise; floats are refused."""

from decimal import ROUND_HALF_UP, Decimal

PAISE = Decimal("0.01")
HUNDRED = Decimal(100)

MoneyInput = Decimal | int | str


def to_money(value: MoneyInput) -> Decimal:
    """Round to 2 decimals (paise), half up. Floats are rejected: they can't hold
    amounts like 0.1 exactly."""
    if isinstance(value, float):
        raise TypeError("Use Decimal, int or str for money, never float")
    return Decimal(value).quantize(PAISE, rounding=ROUND_HALF_UP)


def gst_amount(taxable: MoneyInput, rate_percent: MoneyInput) -> Decimal:
    """Tax on a taxable amount, e.g. gst_amount("122000", "18") == Decimal("21960.00")."""
    if isinstance(rate_percent, float):
        raise TypeError("Use Decimal, int or str for rates, never float")
    return to_money(to_money(taxable) * Decimal(rate_percent) / HUNDRED)


def to_paise(value: MoneyInput) -> int:
    """Whole paise, for exact comparisons (e.g. in pandas): 21960.50 -> 2196050."""
    return int(to_money(value) * 100)
