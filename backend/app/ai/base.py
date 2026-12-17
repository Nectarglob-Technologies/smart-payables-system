"""What an extractor returns, and the interface every provider follows.

Extractors return text exactly as printed ("12-11-2026", "1,27,440.00") with a confidence
per field. Turning that into dates and Decimals is done once, by our own code
(app/services/invoices/normalize.py), so the fake and Azure Document Intelligence are
treated the same way.
"""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

# Header fields an extractor may return (any may be missing).
HEADER_FIELDS = (
    "vendor_name", "vendor_gstin", "buyer_gstin", "invoice_no", "invoice_date", "due_date",
    "po_reference", "place_of_supply", "taxable_amount", "cgst_amount", "sgst_amount",
    "igst_amount", "cess_amount", "round_off", "grand_total", "bank_account_no", "bank_ifsc",
    "irn", "vendor_pan", "currency", "reverse_charge",  # B4
)  # fmt: skip

# Where a value came from (extracted_field.source, B1). None = read by the extractor.
FieldSource = Literal["page", "qr", "microsoft", "calculated", "learned"]  # learned: B4b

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
    # B1: where the value came from, and why a person should look (shown in the review screen)
    source: FieldSource | None = None
    note: str | None = None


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
    # B1: the e-invoice QR exactly as read (its signature is checked when saving), notes about
    # the reading (e.g. "only pages 1-10 read"), and the extractor's full answer, kept so it
    # can be read again later without paying for a new call. None for the fake.
    qr_token: str | None = None
    notes: tuple[str, ...] = ()
    handwritten: bool = False  # B4: most of the text was handwritten
    raw: dict[str, Any] | None = field(default=None, compare=False, repr=False)

    def get(self, name: str) -> Field:
        return self.fields.get(name) or Field(None, 0.0)

    @property
    def confidence(self) -> float:
        """Overall confidence: the weakest of the fields that matter most."""
        key = ("invoice_no", "invoice_date", "grand_total", "vendor_gstin")
        return min(self.get(name).confidence for name in key)


class InvoiceExtractor(Protocol):
    def extract(self, content: bytes, *, filename: str) -> ExtractedInvoice: ...
