"""The 3-way match as a pure function: invoice lines + PO lines + receipts in, result out.

For every invoice line:
1. choose the PO line(s): the person's choice, else the same BC item, else HSN + a similar
   description (charge lines like freight: description or price); POs named on the invoice first
2. take quantity from what is still billable: received in BC, minus already invoiced in BC,
   minus what our other open invoices have claimed; oldest receipt first
3. compare the price with the PO price (after PO discount) and apply the tolerance rule

Every line is matched against a goods receipt, services too (someone confirms the work in BC).
"""

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from difflib import SequenceMatcher
from typing import Literal

CENT = Decimal("0.01")
ZERO = Decimal(0)

VarianceType = Literal["price", "quantity", "missing_receipt", "missing_po_line"]
EXCEPTION_FOR: dict[str, str] = {
    "price": "price_variance",
    "quantity": "quantity_variance",
    "missing_receipt": "missing_receipt",
    "missing_po_line": "missing_po",
}


@dataclass(frozen=True)
class InvoiceLine:
    id: uuid.UUID
    line_no: int
    description: str
    item_id: uuid.UUID | None
    hsn: str | None
    qty: Decimal | None
    unit_price: Decimal | None
    taxable: Decimal
    gst_rate: Decimal | None = None
    manual_po_line_id: uuid.UUID | None = None

    @property
    def quantity(self) -> Decimal:
        return self.qty if self.qty and self.qty > 0 else Decimal(1)

    @property
    def price(self) -> Decimal:
        """Rate per unit; for a line without a rate, taxable / quantity."""
        if self.unit_price is not None:
            return self.unit_price
        return (self.taxable / self.quantity).quantize(Decimal("0.0001"))


@dataclass(frozen=True)
class Receipt:
    id: uuid.UUID
    receipt_no: str
    receipt_date: date
    available: Decimal  # received, not invoiced in BC, not claimed by our other invoices


@dataclass(frozen=True)
class PoLine:
    id: uuid.UUID
    po_no: str
    order_date: date
    line_no: int
    line_type: str  # item, gl_account, charge, ...
    item_id: uuid.UUID | None
    description: str
    hsn: str | None
    unit_cost: Decimal
    discount_pct: Decimal
    qty_ordered: Decimal
    qty_received: Decimal  # in BC
    receipts: tuple[Receipt, ...] = ()

    @property
    def net_cost(self) -> Decimal:
        return (self.unit_cost * (1 - self.discount_pct / 100)).quantize(Decimal("0.0001"))

    @property
    def available(self) -> Decimal:
        return sum((r.available for r in self.receipts), ZERO)


@dataclass(frozen=True)
class Tolerance:
    price_pct: Decimal
    price_amount: Decimal
    qty_pct: Decimal = ZERO
    qty_amount: Decimal = ZERO


@dataclass(frozen=True)
class Allocation:
    invoice_line_id: uuid.UUID
    po_line_id: uuid.UUID
    receipt_id: uuid.UUID | None
    qty: Decimal
    amount: Decimal
    method: Literal["auto", "suggested", "manual"]
    confidence: Decimal


@dataclass(frozen=True)
class Variance:
    invoice_line_id: uuid.UUID
    line_no: int
    variance_type: VarianceType
    expected: Decimal | None
    actual: Decimal | None
    amount: Decimal  # taxable value of the difference (what a debit note would recover)
    pct: Decimal | None
    within_tolerance: bool
    message: str
    po_line_id: uuid.UUID | None = None
    gst_rate: Decimal | None = None


@dataclass
class MatchResult:
    status: Literal["matched", "within_tolerance", "variance", "unmatched"]
    allocations: list[Allocation] = field(default_factory=list)
    variances: list[Variance] = field(default_factory=list)


def match(
    lines: list[InvoiceLine], po_lines: list[PoLine], referenced_pos: set[str], tolerance: Tolerance
) -> MatchResult:
    result = MatchResult("matched")
    used: dict[uuid.UUID, Decimal] = {}  # receipt id -> qty taken by earlier lines of this invoice

    for line in lines:
        candidates, method, confidence = _candidates(line, po_lines, referenced_pos)
        if not candidates:
            where = "the POs on the invoice" if referenced_pos else "this vendor's open POs"
            result.variances.append(
                Variance(
                    line.id,
                    line.line_no,
                    "missing_po_line",
                    None,
                    line.taxable,
                    line.taxable,
                    None,
                    False,
                    f"Line {line.line_no} ({line.description or 'no description'}): "
                    f"not found on {where}",
                    gst_rate=line.gst_rate,
                )
            )
            continue

        wanted = line.quantity
        taken = ZERO
        for po in candidates:
            for receipt in sorted(po.receipts, key=lambda r: (r.receipt_date, r.receipt_no)):
                free = receipt.available - used.get(receipt.id, ZERO)
                if free <= 0 or taken >= wanted:
                    continue
                qty = min(free, wanted - taken)
                used[receipt.id] = used.get(receipt.id, ZERO) + qty
                taken += qty
                result.allocations.append(
                    Allocation(
                        line.id,
                        po.id,
                        receipt.id,
                        qty,
                        _money(qty * line.price),
                        method,
                        confidence,
                    )
                )
            if taken >= wanted:
                break

        best = candidates[0]
        short = wanted - taken
        if short > 0:
            result.variances.append(
                _quantity_variance(line, best, candidates, wanted, taken, short, tolerance)
            )
        price = _price_variance(line, best, taken or wanted, tolerance)
        if price is not None:
            result.variances.append(price)

    if result.variances and not result.allocations:
        result.status = "unmatched"
    elif any(not v.within_tolerance for v in result.variances):
        result.status = "variance"
    elif result.variances:
        result.status = "within_tolerance"
    return result


# ------------------------------------------------------------------ choosing PO lines


def _candidates(
    line: InvoiceLine, po_lines: list[PoLine], referenced: set[str]
) -> tuple[list[PoLine], Literal["auto", "suggested", "manual"], Decimal]:
    if line.manual_po_line_id is not None:
        chosen = [p for p in po_lines if p.id == line.manual_po_line_id]
        if chosen:
            return chosen, "manual", Decimal(1)

    pool = [p for p in po_lines if p.po_no in referenced] if referenced else list(po_lines)
    found, confidence = _pick(line, pool)
    method: Literal["auto", "suggested"] = "auto"
    if not found and referenced:  # not on the POs named: try the vendor's other open POs
        found, confidence = _pick(line, [p for p in po_lines if p.po_no not in referenced])
        method = "suggested"
    if found and confidence < Decimal("0.9"):
        method = "suggested"
    # Most billable quantity first, then oldest PO, then closest price.
    found.sort(
        key=lambda p: (
            p.available <= 0,
            p.order_date,
            abs(p.net_cost - line.price),
            p.po_no,
            p.line_no,
        )
    )
    return found, method, confidence


def _pick(line: InvoiceLine, pool: list[PoLine]) -> tuple[list[PoLine], Decimal]:
    if line.item_id is not None:
        same_item = [p for p in pool if p.item_id == line.item_id]
        if same_item:
            return same_item, Decimal(1)
    scored = []
    for p in pool:
        if line.item_id is not None and p.item_id is not None:
            continue  # both are items, but different ones
        text = similarity(line.description, p.description)
        same_hsn = bool(
            line.hsn and p.hsn and (line.hsn.startswith(p.hsn) or p.hsn.startswith(line.hsn))
        )
        same_price = p.net_cost == line.price
        score = max(
            text,
            0.75 if same_hsn and text >= 0.4 else 0,
            0.7 if same_price and p.item_id is None else 0,
        )
        if score >= 0.6:
            scored.append((score, p))
    if not scored:
        return [], ZERO
    top = max(score for score, _ in scored)
    return [p for score, p in scored if score == top], Decimal(str(round(top, 2)))


def similarity(a: str, b: str) -> float:
    left, right = " ".join(a.lower().split()), " ".join(b.lower().split())
    if not left or not right:
        return 0.0
    if left in right or right in left:
        return 0.95
    return SequenceMatcher(None, left, right).ratio()


# ------------------------------------------------------------------ variances


def _quantity_variance(
    line: InvoiceLine,
    best: PoLine,
    candidates: list[PoLine],
    wanted: Decimal,
    taken: Decimal,
    short: Decimal,
    tolerance: Tolerance,
) -> Variance:
    received = sum((p.qty_received for p in candidates), ZERO)
    pos = ", ".join(dict.fromkeys(p.po_no for p in candidates))
    amount = _money(short * line.price)
    pct = (short / wanted * 100).quantize(CENT) if wanted else None
    within = (pct is not None and pct <= tolerance.qty_pct) and amount <= tolerance.qty_amount
    label = f"Line {line.line_no} ({line.description})"
    if received == 0:
        return Variance(
            line.id,
            line.line_no,
            "missing_receipt",
            wanted,
            ZERO,
            amount,
            Decimal(100),
            False,
            f"{label}: nothing received yet on {pos} (billed {_q(wanted)})",
            best.id,
            line.gst_rate,
        )
    if taken == 0:
        message = (
            f"{label}: billed {_q(wanted)}, but everything received on {pos} is already "
            "invoiced (in BC or by another invoice here)"
        )
    else:
        message = (
            f"{label}: billed {_q(wanted)}, only {_q(taken)} received and not yet invoiced on {pos}"
        )
    return Variance(
        line.id,
        line.line_no,
        "quantity",
        taken,
        wanted,
        amount,
        pct,
        within,
        message,
        best.id,
        line.gst_rate,
    )


def _price_variance(
    line: InvoiceLine, best: PoLine, qty: Decimal, tolerance: Tolerance
) -> Variance | None:
    expected = best.net_cost
    actual = line.price
    if actual <= expected:
        return None  # same or cheaper than agreed: nothing to recover
    pct = ((actual - expected) / expected * 100).quantize(CENT) if expected else Decimal(100)
    amount = _money((actual - expected) * qty)
    within = pct <= tolerance.price_pct and amount <= tolerance.price_amount
    word = "within" if within else "over"
    return Variance(
        line.id,
        line.line_no,
        "price",
        expected,
        actual,
        amount,
        pct,
        within,
        f"Line {line.line_no} ({line.description}): rate {_q(actual)} vs PO {best.po_no} "
        f"{_q(expected)} (+{pct}%, Rs {amount}), {word} the tolerance "
        f"({_q(tolerance.price_pct)}% / Rs {_q(tolerance.price_amount)})",
        best.id,
        line.gst_rate,
    )


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _q(value: Decimal) -> str:
    """12.5000 -> '12.5', 1000.000 -> '1000'."""
    text = f"{value.normalize():f}"
    return text
