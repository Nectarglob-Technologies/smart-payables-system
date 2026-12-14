# Smart Payables test data in Business Central

Created by the `bc-test-data` extension ("Create test data") in company `Smart Payables Test Co`.
Every value is **fictional**. The GSTINs have valid check digits so BC accepts them, but they
must never be sent to a live GST lookup (use the GSP sandbox's own test GSTINs in A4).

## Company (buyer)

| Item | Value |
|---|---|
| Company | Smart Payables Test Co, Pune, Maharashtra |
| PAN | `AABCS1234K` |
| GSTIN, Maharashtra | `27AABCS1234K1ZG` |
| GSTIN, Karnataka | `29AABCS1234K1ZC` |

## Vendors

| No. | Name | State | GSTIN | PAN | Bank account (IFSC) | Tests |
|---|---|---|---|---|---|---|
| `SP-V001` | Apex Steel Supplies | Gujarat (24) | `24AAACA5678M1ZD` | `AAACA5678M` | …9087 (`SPTB0000101`) | Inter-state IGST, the worked example, bank-change fraud |
| `SP-V002` | Pune Fasteners Pvt Ltd | Maharashtra (27) | `27AADCP4321Q1Z3` | `AADCP4321Q` | …2345 (`SPTB0000202`) | Intra-state CGST + SGST, one invoice over two POs |
| `SP-V003` | Bright IT Services Pvt Ltd | Karnataka (29) | `29AAFCB8765R1ZL` | `AAFCB8765R` | …6789 (`SPTB0000303`) | Services (SAC), two-way matching, later TDS 194J |

`SPTB` = "Smart Payables Test Bank": clearly not a real bank code.

## Items

| No. | Description | Unit | Type | GST group | HSN/SAC |
|---|---|---|---|---|---|
| `SP-ROD12` | MS steel rod 12mm | KG | Inventory | `SP-G18` | 7214 |
| `SP-PLATE5` | Steel plate 5mm | PCS | Inventory | `SP-G18` | 7208 |
| `SP-BOLT10` | Hex bolt M10 | PCS | Inventory | `SP-G18` | 7318 |
| `SP-ITSUP` | IT support services | HOUR | Service | `SP-S18` | 998313 |

## Purchase orders and receipts

BC assigns the order and receipt numbers. Each order's **Vendor Order No.** holds its scenario
tag (`SP-TEST-A` …), and the result text of "Create test data" lists the mapping.

| Scenario | Vendor | Order lines | Receipts (delivery challan) | Tests |
|---|---|---|---|---|
| **A** (worked example) | Apex Steel | Rod 1,000 kg @ ₹60; Plate 50 pcs @ ₹1,200 | `DC-501`: rod 600, plate 40. `DC-502`: rod 400 | One PO line over two GRNs; 10 plates never arrive (short supply). The vendor's invoice later bills ₹62/kg and 50 plates |
| **B** | Pune Fasteners | Bolt 500 pcs @ ₹12 | `DC-611`: 500 | With C: one invoice covering two POs |
| **C** | Pune Fasteners | Bolt 300 pcs @ ₹12 | `DC-612`: 300 | (see B) |
| **D** | Bright IT Services | IT support 40 hours @ ₹1,500 | none | Two-way matching (no goods receipt) |

## Invoices (later)

The vendor invoices for these scenarios are **not** created in BC: in Smart Payables they arrive
as PDFs (A3), get checked (A4) and matched (A5). The fake extractor and test invoice PDFs will
use the numbers above. Scenario A's invoice is INV/2026/778: rod at ₹62/kg, 50 plates, IGST
₹21,960, total ₹1,43,960, bank account ending 4421 (not the verified …9087).

## Resetting

Posted receipts can't be deleted in BC. To start again: delete `Smart Payables Test Co`, copy
`SP Template` to a new `Smart Payables Test Co`, and run "Create test data" there. Running it
twice in the same company is safe: existing records are skipped.
