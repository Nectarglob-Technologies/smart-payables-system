# BC connector API contract

What the backend sync reads from Business Central. The connector extension (`bc-extension\`,
A2b) publishes these APIs; the fake BC (`backend\app\integrations\bc\fake.py`) returns the same
shape. Both sides must change together.

**Base address:**
`https://api.businesscentral.dynamics.com/v2.0/{tenant}/{environment}/api/smartpayables/ap/v1.0/companies({companyId})/{entity}`

The company id is looked up by name through BC's standard API:
`.../api/v2.0/companies?$filter=name eq '{BC_COMPANY_NAME}'`.

**Every record has** `id` (BC SystemId, GUID) and `lastModifiedDateTime` (UTC). Delta syncs
send `$filter=lastModifiedDateTime gt {time}`. All APIs are **read-only** (GET).

| Entity | Fields |
|---|---|
| `companyGstRegistrations` | `gstRegistrationNo`, `stateCode`, `gstStateCode`, `description` |
| `vendors` | `number`, `displayName`, `panNo`, `gstRegistrationNo`, `gstVendorType`, `stateCode`, `email`, `phoneNumber`, `blocked` (`" "`, `Payment`, `All`); 1.1: `msmeCategory`, `udyamNo`, `msmeActivity`, `msmeWrittenAgreement`, `eInvoiceApplicable`, `paymentTermsCode`, `paymentTermsDays` |
| `vendorBankAccounts` | `vendorNumber`, `code`, `name`, `bankAccountNo`, `ifscCode` |
| `items` | `number`, `displayName`, `type`, `baseUnitOfMeasure`, `hsnSacCode`, `gstGroupCode`, `blocked` (boolean) |
| `purchaseOrders` | `number`, `vendorNumber`, `vendorOrderNo`, `orderDate`, `status` (`Open`, `Released`, `Pending Approval`), `currencyCode` (empty = INR), `amountExcludingTax` |
| `purchaseOrderLines` | `documentNumber`, `lineNo`, `lineType` (`Item`, `G/L Account`, `Fixed Asset`, `Charge (Item)`, `Resource`; others ignored), `itemNumber`, `glAccountNumber`, `description`, `unitOfMeasure`, `quantity`, `quantityReceived`, `quantityInvoiced`, `directUnitCost`, `lineDiscountPercent`, `hsnSacCode`, `gstGroupCode`, `expectedReceiptDate`; 1.1: `locationCode`, `shortcutDimension1Code`, `shortcutDimension2Code` |
| `purchaseReceipts` | `number`, `vendorNumber`, `orderNumber`, `postingDate`, `vendorShipmentNo` |
| `purchaseReceiptLines` | `documentNumber`, `lineNo`, `orderNumber`, `orderLineNo`, `itemNumber`, `description`, `unitOfMeasure`, `quantity`, `quantityInvoiced`, `directUnitCost`; 1.1: `locationCode`, `shortcutDimension1Code`, `shortcutDimension2Code` |
| `postedPurchaseInvoices`, `openPurchaseInvoices` (1.1) | `number`, `vendorNumber`, `vendorInvoiceNo`, `postingDate`, `dueDate`, `amountIncludingTax`, `remainingAmount`, `closed`, `lastPaymentDate`, `onHold` (positive amounts; open = still owed) |

**How the sync stores them** (`backend\app\services\bc_sync\`):

| Entity | Table | Matched on |
|---|---|---|
| companyGstRegistrations | `company_gst_registration` | GSTIN |
| vendors | `vendor` + `vendor_gstin` | BC id |
| vendorBankAccounts | `vendor_bank_account` (fingerprint + last 4 only) | vendor + fingerprint + IFSC |
| items | `item` | BC id |
| purchaseOrders / lines | `purchase_order` / `purchase_order_line` | BC id / order + line no. |
| purchaseReceipts / lines | `goods_receipt` / `goods_receipt_line` | BC id / receipt + line no. |

Bad values (invalid GSTIN, PAN or IFSC) become warnings in `sync_run`, not failures.
