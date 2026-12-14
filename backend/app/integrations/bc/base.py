"""The Business Central interface. The sync only uses this, never HTTP directly.

Each entity is one custom API page of the connector extension (bc-extension). Records are
plain dicts in the API's JSON shape (camelCase); every record has "id" (BC SystemId) and
"lastModifiedDateTime". The full field list per entity is in docs\\bc_api_contract.md.
"""

from collections.abc import Iterator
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


class BcClient(Protocol):
    def describe(self) -> str:
        """Short text for the status screen, e.g. "fake" or "sandbox BC-Project2-Dev"."""
        ...

    def fetch(self, entity: BcEntity, modified_since: str | None = None) -> Iterator[BcRecord]:
        """All records of an entity, or only those changed after modified_since (ISO time)."""
        ...
