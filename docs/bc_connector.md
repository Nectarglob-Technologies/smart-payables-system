# Smart Payables Connector (BC extension)

`bc-extension\` is the part of Smart Payables that runs **inside** Business Central. It
publishes twelve **read-only** APIs (eight in version 1.0) that the backend sync reads (fields: `docs\bc_api_contract.md`).
From version 1.4 it also has one API that **writes**: it creates (and optionally posts) purchase
invoices for approved invoices, and from 1.5 credit memos for debit notes
(`docs\bc_posting.md`). Everything else stays read-only. Customers will install this extension;
`bc-test-data\` is for development only.

| API (entity set) | BC table | Page |
|---|---|---|
| `companyGstRegistrations` | GST Registration Nos. (India) | 50120 |
| `vendors` | Vendor | 50121 |
| `vendorBankAccounts` | Vendor Bank Account | 50122 |
| `items` | Item | 50123 |
| `purchaseOrders` | Purchase Header (orders) | 50124 |
| `purchaseOrderLines` | Purchase Line (orders) | 50125 |
| `purchaseReceipts` | Purch. Rcpt. Header | 50126 |
| `purchaseReceiptLines` | Purch. Rcpt. Line | 50127 |
| `postedPurchaseInvoices` (1.1) | Vendor Ledger Entry (invoices) | 50128 |
| `openPurchaseInvoices` (1.1) | Vendor Ledger Entry (open invoices) | 50129 |
| `itemUnitsOfMeasure` (1.2) | Item Unit of Measure | 50130 |
| `locations` (1.3) | Location (with the India fields State Code and GST Registration No.) | 50131 |
| `postingRequests` (1.4, **writes**; 1.5: credit memos) | SP Posting Request (table 50122) → Purchase Header/Line | 50132 |
| `postingSetupChecks` (1.4) | Temporary checks (table 50123): LCY, number series, GST, item charges; 1.5: TAN, TDS sections, exchange rates | 50133 |

Version 1.5.0.0 (B6b) adds the request type `CreditMemo` (applied to the posted invoice), the
invoice currency (BC's exchange rate comes back as `exchangeRate`), the TDS section on each
line, the Bill of Entry (header) and GST assessable value / custom duty (lines) for imports,
and `tdsAmount` (TDS Entry) on `postingRequests` and `postedPurchaseInvoices`. A request created
here and posted later by an accountant now reads back as `Posted` with its posted no. The setup
check adds the TAN, the TDS sections and the latest exchange rates. India fields are still set
by name (*TDS Section Code*, *Bill of Entry No.*, *GST Assessable Value*, …).

Version 1.4.0.0 (B6a) adds the posting request API. The backend sends one request per approved
invoice (or payment hold) with a unique key and calls its action `process`; codeunit 50122
*SP Posting Processor* creates the purchase invoice (receipt lines through BC's Get Receipt
Lines, item charges, dimensions, location, On Hold) and posts it when asked. Codeunit 50123
*SP Field Writer* sets India fields by name; codeunit 50124 *SP GST Reader* reads the posted GST
from the Detailed GST Ledger. `postedPurchaseInvoices` gains `preAssignedNo` and `gstAmount`, so
the sync recognises invoices that an accountant posted in BC. New permission set 50121
`SP CONNECTOR POST`.

Version 1.3.0.0 (B3) adds the locations page (read through a temporary buffer table 50121,
like the GST registrations, so no India dependency) and read access to **Location**, for the
place-of-supply check.

Version 1.2.0.0 (B2) adds the item units page (MT = 1000 KG, BOX = 100 PCS) so invoices in
another unit than the PO can be converted, and read access to **Item Unit of Measure**. With
an older connector the sync logs a warning and skips it; common units (KG/MT, PCS/DOZEN) still
convert.

Version 1.1.1 (A9) only widens the permission set: read access to **Company Information** and
**General Ledger Setup**, so the sync can read BC's local currency (LCY Code) through the
standard API `companyInformation`. The quality report warns when it isn't INR.

Version 1.1 (B0) also adds a group **"MSME and e-invoicing (Smart Payables)"** to the vendor
card (table extension 50120 on Vendor), the location and global dimensions on order and receipt
lines, and webhook support (`docs\bc_realtime.md`).

Address: `https://api.businesscentral.dynamics.com/v2.0/{tenant}/BC-Project2-Dev/api/smartpayables/ap/v1.0/companies({companyId})/{entity set}`

**India fields are read by name** (GST Registration No., P.A.N. No., HSN/SAC Code, GST Group
Code, GST Vendor Type, State Code, and the GST Registration Nos. table), so the extension needs
no dependency on Microsoft's India apps. A field with a different name in your BC version comes
back **empty** rather than failing; `scripts\bc_check.ps1` then shows it. Once symbols are
downloaded, these can become direct references.

## Publish it

Needs the **SUPER** permission set in `BC-Project2-Dev` (or extension management rights).

1. VS Code → **File → Open Folder…** → `C:\Projects\smart-payables-system\bc-extension`.
2. `Ctrl+Shift+P` → **AL: Download symbols** (add `"tenant": "yourdomain.onmicrosoft.com"` to
   `.vscode\launch.json` if the environment isn't found).
3. **F5**. Compile errors: copy the full text of the **Problems** panel and send it to the team.

Check in BC: search **Extension Management**: *Smart Payables Connector* is listed as installed.

## Give the backend's app access

On BC's **Microsoft Entra Applications** page, open the backend's app (see
`docs\bc_connect_sandbox.md`) and add these **User Permission Sets**, company
`Smart Payables Test Co`:

| Permission set | Why |
|---|---|
| `SP CONNECTOR READ` | The ten APIs and the tables they read (incl. vendor ledger, payment terms) |
| `D365 READ` | Read access to the India GST tables, which this extension doesn't name |
| `SP CONNECTOR POST` (1.4) | The posting request API and the tables it writes |
| `D365 PURCH DOC, POST` (1.4) | Create and post purchase invoices and credit memos |

## Test it

```powershell
scripts\bc_check.ps1
```

Every line should say `OK` with the test data counts: 2 GST registrations, 3 vendors, 3 bank
accounts, 4 items, 4 orders, 5 order lines, 4 receipts, 5 receipt lines. `FAIL` and `WARN` lines
say what's wrong (login, permission, missing extension, or a field the contract expects).
Then run `scripts\sync_bc.ps1 -Full`.
