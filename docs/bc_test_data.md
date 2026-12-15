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
| `SP-V003` | Bright IT Services Pvt Ltd | Karnataka (29) | `29AAFCB8765R1ZL` | `AAFCB8765R` | …6789 (`SPTB0000303`) | Services (SAC), two-way matching, later TDS 194J. MSME small, services, 30 days |
| `SP-V004` (1.1) | Shree Packaging Industries | Gujarat (24) | `24AAKCS1357P1ZV` | `AAKCS1357P` | …1100 (`SPTB0000404`) | MSME micro, manufacturing, 30 days; cartons at 5% |
| `SP-V005` (1.1) | Deccan Traders | Maharashtra (27) | `27AAHFD2468L1Z3` | `AAHFD2468L` | …5566 (`SPTB0000505`) | MSME micro but a trader (not covered); GSTIN cancelled (fake GST portal) |

Payment terms (1.1): SP-V001 60 days, SP-V002/003/004 30 days, SP-V005 45 days (codes `60D`, `30D`,
`45D`, created if missing). The MSME fields need the Smart Payables Connector 1.1.

`SPTB` = "Smart Payables Test Bank": clearly not a real bank code.

## Items

| No. | Description | Unit | Type | GST group | HSN/SAC |
|---|---|---|---|---|---|
| `SP-ROD12` | MS steel rod 12mm | KG | Inventory | `SP-G18` | 7214 |
| `SP-PLATE5` | Steel plate 5mm | PCS | Inventory | `SP-G18` | 7208 |
| `SP-BOLT10` | Hex bolt M10 | PCS | Inventory | `SP-G18` | 7318 |
| `SP-ITSUP` | IT support services | HOUR | Service | `SP-S18` | 998313 |
| `SP-NUT10` (1.1) | Hex nut M10 | PCS | Inventory | `SP-G18` | 7318 |
| `SP-CARTON` (1.1) | Corrugated carton 5-ply | PCS | Inventory | `SP-G5` (optional) | 481910 |

## Purchase orders and receipts

BC assigns the order and receipt numbers. Each order's **Vendor Order No.** holds its scenario
tag (`SP-TEST-A` …), and the result text of "Create test data" lists the mapping.

| Scenario | Vendor | Order lines | Receipts (delivery challan) | Tests |
|---|---|---|---|---|
| **A** (worked example) | Apex Steel | Rod 1,000 kg @ ₹60; Plate 50 pcs @ ₹1,200 | `DC-501`: rod 600, plate 40. `DC-502`: rod 400 | One PO line over two GRNs; 10 plates never arrive (short supply). The vendor's invoice later bills ₹62/kg and 50 plates |
| **B** | Pune Fasteners | Bolt 500 pcs @ ₹12 | `DC-611`: 500 | With C: one invoice covering two POs |
| **C** | Pune Fasteners | Bolt 300 pcs @ ₹12 | `DC-612`: 300 | (see B) |
| **D** | Bright IT Services | IT support 40 hours @ ₹1,500 | none | Two-way matching (no goods receipt) |
| **E** (1.1) `PO-1005` | Apex Steel | Rod 200 kg @ ₹60; freight ₹2,500 (G/L) | `DC-801` (12 Nov) | Price variance; freight line |
| **F** `PO-1006` | Pune Fasteners | Bolt 1,000 @ ₹12 | `DC-802` (13 Nov) | Debit note |
| **G** `PO-1007` | Pune Fasteners | Nut 500 @ ₹5 | `DC-803` (14 Nov), **invoiced in BC** | Fully invoiced PO |
| **H** `PO-1008` | Shree Packaging | Carton 2,000 @ ₹18 | `DC-804` (15 Nov) | MSME deadline |
| **I** `PO-1009` | Deccan Traders | Plate 20 @ ₹1,150 | `DC-805` (16 Nov) | Cancelled GSTIN, trader |
| **J** `PO-1010` | Apex Steel | Rod 15,000 kg @ ₹62 | `DC-806` (17 Nov) | Over ₹10 lakh (finance head approval) |

Orders E-J get the numbers `PO-1005` ... `PO-1010` when the purchase order number series allows typed
numbers ("Manual Nos."), otherwise the next number from the series (the result lists them). Receipt
numbers always come from BC's series. Each receipt is posted on its own: a failure is listed and the
rest continue. The freight line needs a direct-posting G/L account whose name contains "freight".

## Invoices (later)

The vendor invoices for these scenarios are **not** created in BC: in Smart Payables they arrive
as PDFs (A3), get checked (A4) and matched (A5). The fake extractor and test invoice PDFs will
use the numbers above. Scenario A's invoice is INV/2026/778: rod at ₹62/kg, 50 plates, IGST
₹21,960, total ₹1,43,960, bank account ending 4421 (not the verified …9087).

## Resetting

Posted receipts can't be deleted in BC. To start again: delete `Smart Payables Test Co`, copy
`SP Template` to a new `Smart Payables Test Co`, and run "Create test data" there. Running it
twice in the same company is safe: existing records are skipped.

## Setup by code (1.2)

The page **Smart Payables Test Data** has a **Prepare setup** button. It adds only what is missing:

- units of measure `KG`, `PCS`, `HOUR`
- "Manual Nos." on the vendor, item and purchase order number series (so `SP-V004`, `SP-NUT10` and
  `PO-1005` ... `PO-1010` can be typed)
- GST groups `SP-G18`, `SP-S18`, `SP-G5` and HSN/SAC `7214`, `7208`, `7318`, `998313`, `481910`, `996511`
- G/L account `SP-FREIGHT` "Freight Inward" (posting setup copied from an existing direct-posting
  purchase account), unless an account with "freight" in its name already exists

## Manual: GST rates

GST rates live in BC India's tax engine (**Tax Types** → `GST` → **Tax Rates**), which stores them
against internal column IDs that differ between versions. Writing them by code could set a wrong
rate silently, so add these two lines by hand, from 01-04-2026, no end date:

| GST Group | HSN/SAC | From state (vendor) | To state (company) | Rate |
|---|---|---|---|---|
| `SP-G5` | `481910` | `GJ` | `MH` | IGST 5% |
| `SP-S18` | `996511` | `GJ` | `MH` | IGST 18% |

Copy an existing `SP-G18` GJ → MH line as the pattern: same columns, only group, HSN and rate change.

## Location PUNE and redoing the orders (1.3)

BC India looks up the GST rate by the vendor's state **and the state of the order's location**.
Orders without a location get GST 0. **Prepare setup** now also creates location `PUNE` ("Pune
plant", state `MH`, GSTIN `27AABCS1234K1ZG`) and copies the inventory posting setup to it;
**Create test data** puts new orders on `PUNE`.

**Redo test orders** fixes orders created before 1.3: for scenarios A-F and H-J it undoes the
receipts, deletes the order and creates it again on `PUNE`, numbered `PO-1001` ... `PO-1010` as in
the fake BC. Scenario G is left as it is (its invoice `SP-TEST-G-INV` is posted; it stays without
GST, which doesn't matter for "PO already invoiced"). The undone receipts stay in BC's history
with their correction lines; BC's receipt numbers change.
