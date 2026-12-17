"""Turns text as printed on an invoice into clean values.

Indian invoices write the same thing in many ways: "12-11-2026", "12/11/2026",
"12 Nov 2026", "12-Nov-26"; "1,27,440.00", "Rs. 1,27,440", "INR 127440". Dates are read
day-first (Indian style). Money is always Decimal.
"""

import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")

DATE_FORMATS = (
    "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%d-%m-%y", "%d/%m/%y", "%d.%m.%y",
    "%d %b %Y", "%d-%b-%Y", "%d %b %y", "%d-%b-%y", "%d %B %Y", "%d-%B-%Y", "%b %d, %Y",
    "%B %d, %Y", "%d %b, %Y", "%Y/%m/%d",
)  # fmt: skip

CURRENCY_RE = re.compile(r"(?i)(rs\.?|inr|₹|/-|usd|eur|gbp|us\$|\$|€|£)")
# B4: currencies printed by foreign suppliers (code or symbol -> ISO code)
CURRENCIES = {"INR": "INR", "RS": "INR", "₹": "INR", "USD": "USD", "US$": "USD", "$": "USD",
              "EUR": "EUR", "€": "EUR", "GBP": "GBP", "£": "GBP", "JPY": "JPY", "¥": "JPY",
              "CNY": "CNY", "RMB": "CNY", "AED": "AED", "SGD": "SGD", "CHF": "CHF"}  # fmt: skip
YES = {"yes", "y", "true", "1", "applicable", "reverse charge"}


def currency(value: str | None) -> str | None:
    """'USD', 'US$', '$', 'Rs.' -> ISO code; None if it isn't a currency we know."""
    text = (clean(value) or "").upper().rstrip(".")
    if not text:
        return None
    if text in CURRENCIES:
        return CURRENCIES[text]
    return text if re.fullmatch(r"[A-Z]{3}", text) else None


def yes(value: str | None) -> bool:
    """'Yes', 'Y', 'Applicable' -> True; 'No', empty -> False."""
    return (clean(value) or "").lower().rstrip(".") in YES


def clean(value: str | None) -> str | None:
    """Trimmed text, with inner whitespace collapsed; None for empty."""
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def parse_date(value: str | None) -> date | None:
    text = clean(value)
    if not text:
        return None
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text, flags=re.I).replace("Sept", "Sep")
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_number(value: str | None) -> Decimal | None:
    """'1,27,440.00' -> 127440.00; 'Rs. 500/-' -> 500; '(250.00)' -> -250.00."""
    text = clean(value)
    if not text:
        return None
    text = CURRENCY_RE.sub("", text).replace(",", "").replace(" ", "")
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    if text.endswith("-") and text[:-1].replace(".", "", 1).isdigit():
        text, negative = text[:-1], True
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    return -number if negative else number


def parse_money(value: str | None) -> Decimal | None:
    number = parse_number(value)
    return None if number is None else number.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_percent(value: str | None) -> Decimal | None:
    """'18%' -> 18; '18.00 %' -> 18.00."""
    text = clean(value)
    return parse_number(text.replace("%", "")) if text else None


def clean_code(value: str | None) -> str | None:
    """GSTIN, IFSC, PAN: upper case, no spaces or dashes."""
    text = clean(value)
    if not text:
        return None
    return re.sub(r"[\s\-]", "", text).upper() or None


def digits(value: str | None) -> str | None:
    """Bank account number: digits only."""
    text = clean(value)
    found = re.sub(r"\D", "", text) if text else ""
    return found or None


def state_code(value: str | None) -> str | None:
    """Place of supply '27-Maharashtra' / '27' / 'Maharashtra (27)' -> '27'."""
    text = clean(value)
    match = re.search(r"\b(\d{2})\b", text) if text else None
    return match.group(1) if match else None


def po_numbers(value: str | None) -> list[str]:
    """'PO-1002, PO-1003' / 'PO-1002 & PO-1003' -> ['PO-1002', 'PO-1003']."""
    text = clean(value)
    if not text:
        return []
    parts = re.split(r"\s*(?:,|;|&|\band\b)\s*", text, flags=re.I)
    return [p.strip().upper() for p in parts if p.strip()]


def mask_account(account: str | None) -> str | None:
    """Shown and stored instead of the full number: 'XXXXXXXXXX4433'."""
    if not account:
        return None
    return "X" * max(len(account) - 4, 0) + account[-4:]
