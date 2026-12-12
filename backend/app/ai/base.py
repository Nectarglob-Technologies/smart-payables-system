"""What an extractor returns, and the interface every provider follows."""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class ExtractedLine:
    line_no: int
    description: str
    hsn_sac_code: str | None
    qty: Decimal | None
    uom: str | None
    unit_price: Decimal | None
    taxable_amount: Decimal
    gst_rate: Decimal | None
    cgst_amount: Decimal = Decimal("0.00")
    sgst_amount: Decimal = Decimal("0.00")
    igst_amount: Decimal = Decimal("0.00")
    confidence: float = 1.0


@dataclass(frozen=True)
class ExtractedInvoice:
    vendor_name: str | None
    vendor_gstin: str | None
    buyer_gstin: str | None
    invoice_no: str
    invoice_date: str  # ISO date, e.g. "2026-11-12"
    po_reference: str | None
    taxable_amount: Decimal
    cgst_amount: Decimal
    sgst_amount: Decimal
    igst_amount: Decimal
    grand_total: Decimal
    bank_account_last4: str | None
    bank_ifsc: str | None
    lines: list[ExtractedLine] = field(default_factory=list)
    confidence: float = 1.0
    provider: str = "unknown"


class InvoiceExtractor(Protocol):
    def extract(self, content: bytes, *, filename: str) -> ExtractedInvoice: ...
