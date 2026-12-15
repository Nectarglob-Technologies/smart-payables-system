"""The Business Central interface. The sync only uses this, never HTTP directly.

Each entity is one custom API page of the connector extension (bc-extension). Records are
plain dicts in the API's JSON shape (camelCase); every record has "id" (BC SystemId) and
"lastModifiedDateTime". The full field list per entity is in docs\\bc_api_contract.md.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

BcRecord = dict[str, Any]


class BcEntity(StrEnum):
    COMPANY_GST_REGISTRATIONS = "companyGstRegistrations"
    VENDORS = "vendors"
    VENDOR_BANK_ACCOUNTS = "vendorBankAccounts"
    ITEMS = "items"
    PURCHASE_ORDERS = "purchaseOrders"
    PURCHASE_ORDER_LINES = "purchaseOrderLines"
    PURCHASE_RECEIPTS = "purchaseReceipts"
    PURCHASE_RECEIPT_LINES = "purchaseReceiptLines"
    POSTED_PURCHASE_INVOICES = "postedPurchaseInvoices"  # A8: what's been paid (vendor ledger)
    # B0: the same, only invoices still open (read in full every time: a part payment doesn't
    # change the invoice's own ledger entry, so it isn't "modified" for a delta read)
    OPEN_PURCHASE_INVOICES = "openPurchaseInvoices"


# Entities BC can push change notifications for (webhooks, B0). Company GST registrations are
# built in a temporary table inside BC, which webhooks don't support: they're polled only.
WEBHOOK_ENTITIES: tuple[BcEntity, ...] = (
    BcEntity.VENDORS,
    BcEntity.VENDOR_BANK_ACCOUNTS,
    BcEntity.ITEMS,
    BcEntity.PURCHASE_ORDERS,
    BcEntity.PURCHASE_ORDER_LINES,
    BcEntity.PURCHASE_RECEIPTS,
    BcEntity.PURCHASE_RECEIPT_LINES,
    BcEntity.POSTED_PURCHASE_INVOICES,
)


class BcClient(Protocol):
    def describe(self) -> str:
        """Short text for the status screen, e.g. "fake" or "sandbox BC-Project2-Dev"."""
        ...

    def fetch(self, entity: BcEntity, modified_since: str | None = None) -> Iterator[BcRecord]:
        """All records of an entity, or only those changed after modified_since (ISO time)."""
        ...


# ------------------------------------------------------------------ writing to BC (A7)


class BcPostingError(Exception):
    """BC refused or failed a posting. The posting job retries; after the last attempt a
    "posting failed" exception goes to the AP manager."""


@dataclass(frozen=True)
class PostedDocument:
    document_no: str  # BC's draft / document number
    posted_no: str  # BC's posted document number


class BcWriter(Protocol):
    """Creates documents in BC. Every call carries an idempotency key: sending the same one
    twice returns the first result instead of posting again."""

    def post_purchase_invoice(self, payload: dict[str, Any]) -> PostedDocument: ...

    def create_credit_memo(self, payload: dict[str, Any]) -> PostedDocument: ...

    def set_payment_hold(self, payload: dict[str, Any]) -> PostedDocument:
        """Puts a posted invoice on hold for payment in BC (or lifts the hold)."""
        ...
