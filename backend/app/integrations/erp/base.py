"""What the core of Smart Payables needs from an ERP (A9: ERP-neutral core).

Validation, matching, approvals, MSME and ITC never talk to an ERP: they work on our own
tables (pay.vendor, pay.purchase_order, pay.goods_receipt, ...), which hold neutral keys
(erp_id, erp_no). An ERP connector has two halves:

1. a sync that fills those tables from the ERP (for Business Central: services/bc_sync)
2. a writer that creates documents in the ERP (ErpWriter below; for BC: integrations/bc)

A second ERP (Tally, SAP Business One, ...) adds its own sync and writer and an ERP_TYPE
value; nothing in the core changes.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol


class ErpPostingError(Exception):
    """The ERP refused or failed a posting. The posting job retries; after the last attempt a
    "posting failed" exception goes to the AP manager."""


@dataclass(frozen=True)
class PostedDocument:
    document_no: str  # the ERP's draft / document number
    posted_no: str  # the ERP's posted document number ("" while only created, B6a)
    posted: bool = True  # False: created in the ERP, an accountant posts it there (B6a)
    gst_amount: Decimal | None = None  # the GST the ERP calculated when posting (B6a)
    tds_amount: Decimal | None = None  # the TDS the ERP deducted when posting (B6b)
    exchange_rate: Decimal | None = None  # the ERP's rate for a foreign-currency document (B6b)


class ErpWriter(Protocol):
    """Creates documents in the ERP. Every call carries an idempotency key: sending the same
    one twice returns the first result instead of posting again."""

    def post_purchase_invoice(self, payload: dict[str, Any]) -> PostedDocument: ...

    def create_credit_memo(self, payload: dict[str, Any]) -> PostedDocument: ...

    def post_customs_duty(self, payload: dict[str, Any]) -> PostedDocument:
        """B6b: the customs duty of an import, as a purchase invoice to the customs authority
        spread over the goods received (adds to their cost)."""
        ...

    def set_payment_hold(self, payload: dict[str, Any]) -> PostedDocument:
        """Puts a posted invoice on hold for payment in the ERP (or lifts the hold)."""
        ...
