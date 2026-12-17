"""Charges on invoices (B2): freight, packing, loading, insurance, customs.

A charge line is a line without an item whose description or SAC says it's a charge. It
either matches a charge / G/L line on the PO (like Apex's freight on PO-1005), is accepted
as an unplanned charge within the "charge" tolerance (match_tolerance rule), or goes to
Purchase. A charge billed by another vendor (a transporter's freight for Apex's steel) is
assigned to the receipt lines it belongs to and spread over them by value or quantity; in BC
it becomes an item charge, so the goods' cost includes it (posting: B6).
"""

import re
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")

# charge type, description pattern, SAC prefixes
KINDS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("freight", r"freight|transport|cartage|carriage|lorry|truck|delivery\s*charge|courier"
                r"|\blr\b|shipping", ("9965", "9968")),
    ("packing", r"packing|packaging|forwarding|p\s*&\s*f|crating", ("9985",)),
    ("loading", r"loading|unloading|handling|hamali|labour\s*charge", ("9967",)),
    ("insurance", r"insurance|transit\s*cover", ("9971",)),
    ("customs", r"customs|clearing|clearance|cha\b|port\s*charge|demurrage", ("9967",)),
)  # fmt: skip
OTHER_WORDS = r"\bcharges?\b|\bsurcharge\b|\bfees?\b"


def classify(description: str | None, hsn: str | None, has_item: bool) -> str | None:
    """The charge type of an invoice line, or None for goods and services."""
    if has_item:
        return None
    text = (description or "").lower()
    code = (hsn or "").strip()
    for kind, pattern, _sacs in KINDS:
        if re.search(pattern, text):
            return kind
    for kind, _, sacs in KINDS:
        if code and code.startswith(sacs) and len(code) >= 4:
            return kind
    if re.search(OTHER_WORDS, text):
        return "other"
    return None


def spread(
    amount: Decimal, targets: list[tuple[str, Decimal, Decimal]], basis: str
) -> list[tuple[str, Decimal]]:
    """Splits a charge over receipt lines: (id, quantity, value) -> (id, share).

    By value (default: the costlier goods carry more freight) or by quantity. Shares are
    rounded to paise; the last line takes the rounding difference, so they add up exactly.
    """
    if not targets:
        return []
    weights = [(t[0], t[2] if basis == "value" else t[1]) for t in targets]
    total = sum((w for _, w in weights), Decimal(0))
    if total <= 0:  # nothing to weigh by: equal shares
        weights = [(t[0], Decimal(1)) for t in targets]
        total = Decimal(len(targets))
    shares: list[tuple[str, Decimal]] = []
    given = Decimal(0)
    for index, (target, weight) in enumerate(weights):
        if index == len(weights) - 1:
            share = amount - given
        else:
            share = (amount * weight / total).quantize(CENT, rounding=ROUND_HALF_UP)
        given += share
        shares.append((target, share))
    return shares
