"""What an extractor returns, and the interface every provider follows.

Extractors return text exactly as printed ("12-11-2026", "1,27,440.00") with a confidence
per field. Turning that into dates and Decimals is done once, by our own code
(app/services/invoices/normalize.py), so the fake and Azure Document Intelligence are
treated the same way.
"""

from dataclasses import dataclass, field
from typing import Literal, Protocol

# Header fields an extractor may return (any may be missing).
HEADER_FIELDS = (
    "vendor_name", "vendor_gstin", "buyer_gstin", "invoice_no", "invoice_date", "due_date",
    "po_reference", "place_of_supply", "taxable_amount", "cgst_amount", "sgst_amount",
    "igst_amount", "cess_amount", "round_off", "grand_total", "bank_account_no", "bank_ifsc",
    "irn",
)  # fmt: skip

LINE_FIELDS = (
    "description", "item_code", "hsn_sac_code", "qty", "uom", "unit_price", "taxable_amount",
    "gst_rate", "cgst_amount", "sgst_amount", "igst_amount", "cess_amount", "line_total",
)  # fmt: skip

DocumentKind = Literal["invoice", "credit_note", "debit_note", "not_an_invoice"]


@dataclass(frozen=True)
class Field:
    value: str | None  # as printed; None = not found
    confidence: float  # 0.0 to 1.0
    page: int | None = None
    box: tuple[float, float, float, float] | None = None  # x, y, width, height in PDF points


@dataclass(frozen=True)
class ExtractedLine:
    fields: dict[str, Field]

    def get(self, name: str) -> Field:
        return self.fields.get(name) or Field(None, 0.0)


@dataclass(frozen=True)
class ExtractedInvoice:
    document_kind: DocumentKind
    fields: dict[str, Field]
    lines: list[ExtractedLine] = field(default_factory=list)
    provider: str = "unknown"  # extraction_run.provider: 'fake', 'azure_document_intelligence'
    model_id: str | None = None
    pages: int | None = None

    def get(self, name: str) -> Field:
        return self.fields.get(name) or Field(None, 0.0)

    @property
    def confidence(self) -> float:
        """Overall confidence: the weakest of the fields that matter most."""
        key = ("invoice_no", "invoice_date", "grand_total", "vendor_gstin")
        return min(self.get(name).confidence for name in key)


class InvoiceExtractor(Protocol):
    def extract(self, content: bytes, *, filename: str) -> ExtractedInvoice: ...
