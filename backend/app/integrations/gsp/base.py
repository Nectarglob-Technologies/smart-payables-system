"""What a GSTIN lookup returns, and the interface every GST portal provider follows."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Literal, Protocol

GstinStatus = Literal["active", "cancelled", "suspended", "inactive", "not_found"]


@dataclass(frozen=True)
class GstinInfo:
    gstin: str
    status: GstinStatus
    legal_name: str | None = None
    trade_name: str | None = None
    taxpayer_type: str | None = None  # Regular, Composition, SEZ ...
    state_code: str | None = None
    registration_date: date | None = None
    cancellation_date: date | None = None
    e_invoice_enabled: bool | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class GstPortal(Protocol):
    def lookup(self, gstin: str) -> GstinInfo: ...


# ------------------------------------------------------------------ GSTR-2B (A8)


@dataclass(frozen=True)
class Gstr2bEntry:
    section: str  # B2B, B2BA, CDNR ...
    supplier_gstin: str
    supplier_name: str | None
    document_type: Literal["invoice", "credit_note", "debit_note"]
    document_no: str
    document_date: date
    taxable_amount: Decimal
    igst_amount: Decimal = Decimal(0)
    cgst_amount: Decimal = Decimal(0)
    sgst_amount: Decimal = Decimal(0)
    cess_amount: Decimal = Decimal(0)
    place_of_supply: str | None = None
    reverse_charge: bool = False
    itc_available: bool = True
    itc_unavailable_reason: str | None = None
    supplier_filing_date: date | None = None


@dataclass(frozen=True)
class Gstr2bReturn:
    gstin: str  # our GSTIN (the buyer)
    period: str  # YYYYMM
    generated_on: date | None
    entries: list[Gstr2bEntry]


class Gstr2bSource(Protocol):
    def gstr2b(self, gstin: str, period: str) -> Gstr2bReturn: ...
