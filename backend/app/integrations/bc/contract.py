"""The fields each connector API must return (docs\\bc_api_contract.md, in code).

Used by "scripts\\bc_check.ps1" to compare a real BC's answers with what the sync expects,
and by a test that keeps the fake BC in line with the same contract.
"""

from app.integrations.bc.base import BcEntity

COMMON_FIELDS = ("id", "lastModifiedDateTime")

PAYMENT_FIELDS = (
    "number", "vendorNumber", "vendorInvoiceNo", "postingDate", "amountIncludingTax",
    "remainingAmount", "closed", "lastPaymentDate", "onHold",
)  # fmt: skip

CONTRACT_FIELDS: dict[BcEntity, tuple[str, ...]] = {
    BcEntity.COMPANY_GST_REGISTRATIONS: ("gstRegistrationNo", "stateCode", "gstStateCode", "description"),
    BcEntity.VENDORS: (
        "number", "displayName", "panNo", "gstRegistrationNo", "gstVendorType", "stateCode",
        "email", "phoneNumber", "blocked",
        # B0: MSME fields (connector 1.1 adds them to the vendor card) and payment terms
        "msmeCategory", "udyamNo", "msmeActivity", "msmeWrittenAgreement", "paymentTermsDays",
        # B1: the vendor must issue e-invoices (connector 1.1): no IRN = exception
        "eInvoiceApplicable",
    ),
    BcEntity.VENDOR_BANK_ACCOUNTS: ("vendorNumber", "code", "name", "bankAccountNo", "ifscCode"),
    BcEntity.ITEMS: (
        "number", "displayName", "type", "baseUnitOfMeasure", "hsnSacCode", "gstGroupCode", "blocked",
    ),
    # B2 (connector 1.2): units per item, for invoices billed in another unit than the PO
    BcEntity.ITEM_UNITS_OF_MEASURE: ("itemNumber", "code", "qtyPerUnitOfMeasure"),
    BcEntity.LOCATIONS: ("code", "name", "stateCode", "gstRegistrationNo"),
    BcEntity.PURCHASE_ORDERS: (
        "number", "vendorNumber", "vendorOrderNo", "orderDate", "status", "currencyCode",
        "amountExcludingTax",
    ),
    BcEntity.PURCHASE_ORDER_LINES: (
        "documentNumber", "lineNo", "lineType", "itemNumber", "glAccountNumber", "description",
        "unitOfMeasure", "quantity", "quantityReceived", "quantityInvoiced", "directUnitCost",
        "lineDiscountPercent", "hsnSacCode", "gstGroupCode", "expectedReceiptDate",
        "locationCode", "shortcutDimension1Code", "shortcutDimension2Code",
    ),
    BcEntity.PURCHASE_RECEIPTS: ("number", "vendorNumber", "orderNumber", "postingDate", "vendorShipmentNo"),
    BcEntity.PURCHASE_RECEIPT_LINES: (
        "documentNumber", "lineNo", "orderNumber", "orderLineNo", "itemNumber", "description",
        "unitOfMeasure", "quantity", "quantityInvoiced", "directUnitCost",
        "locationCode", "shortcutDimension1Code", "shortcutDimension2Code",
    ),
    # A8/B0: posted purchase invoices from the vendor ledger, with what is still unpaid
    # (connector 1.1). Older connectors don't have them: the sync skips with a warning.
    BcEntity.POSTED_PURCHASE_INVOICES: PAYMENT_FIELDS,
    BcEntity.OPEN_PURCHASE_INVOICES: PAYMENT_FIELDS,
}  # fmt: skip


def missing_fields(entity: BcEntity, record: dict[str, object]) -> list[str]:
    """Contract fields absent from a record (an empty value counts as present)."""
    expected = COMMON_FIELDS + CONTRACT_FIELDS[entity]
    return [name for name in expected if name not in record]
