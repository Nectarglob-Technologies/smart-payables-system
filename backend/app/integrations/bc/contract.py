"""The fields each connector API must return (docs\\bc_api_contract.md, in code).

Used by "scripts\\bc_check.ps1" to compare a real BC's answers with what the sync expects,
and by a test that keeps the fake BC in line with the same contract.
"""

from app.integrations.bc.base import BcEntity

COMMON_FIELDS = ("id", "lastModifiedDateTime")

CONTRACT_FIELDS: dict[BcEntity, tuple[str, ...]] = {
    BcEntity.COMPANY_GST_REGISTRATIONS: ("gstRegistrationNo", "stateCode", "gstStateCode", "description"),
    BcEntity.VENDORS: (
        "number", "displayName", "panNo", "gstRegistrationNo", "gstVendorType", "stateCode",
        "email", "phoneNumber", "blocked",
    ),
    BcEntity.VENDOR_BANK_ACCOUNTS: ("vendorNumber", "code", "name", "bankAccountNo", "ifscCode"),
    BcEntity.ITEMS: (
        "number", "displayName", "type", "baseUnitOfMeasure", "hsnSacCode", "gstGroupCode", "blocked",
    ),
    BcEntity.PURCHASE_ORDERS: (
        "number", "vendorNumber", "vendorOrderNo", "orderDate", "status", "currencyCode",
        "amountExcludingTax",
    ),
    BcEntity.PURCHASE_ORDER_LINES: (
        "documentNumber", "lineNo", "lineType", "itemNumber", "glAccountNumber", "description",
        "unitOfMeasure", "quantity", "quantityReceived", "quantityInvoiced", "directUnitCost",
        "lineDiscountPercent", "hsnSacCode", "gstGroupCode", "expectedReceiptDate",
    ),
    BcEntity.PURCHASE_RECEIPTS: ("number", "vendorNumber", "orderNumber", "postingDate", "vendorShipmentNo"),
    BcEntity.PURCHASE_RECEIPT_LINES: (
        "documentNumber", "lineNo", "orderNumber", "orderLineNo", "itemNumber", "description",
        "unitOfMeasure", "quantity", "quantityInvoiced", "directUnitCost",
    ),
    # A8: posted purchase invoices with what is still unpaid (vendor ledger). Not yet in the
    # bc-extension: the sync skips it with a warning until the page exists.
    BcEntity.POSTED_PURCHASE_INVOICES: (
        "number", "vendorNumber", "vendorInvoiceNo", "postingDate", "amountIncludingTax",
        "remainingAmount", "closed", "lastPaymentDate",
    ),
}  # fmt: skip


# Optional vendor fields (A8, MSME). Read when present; the bc-extension adds them later.
OPTIONAL_VENDOR_FIELDS = (
    "msmeCategory",
    "udyamNo",
    "msmeActivity",
    "msmeWrittenAgreement",
    "paymentTermsDays",
)


def missing_fields(entity: BcEntity, record: dict[str, object]) -> list[str]:
    """Contract fields absent from a record (an empty value counts as present)."""
    expected = COMMON_FIELDS + CONTRACT_FIELDS[entity]
    return [name for name in expected if name not in record]
