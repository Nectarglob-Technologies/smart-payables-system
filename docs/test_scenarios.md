# Test scenarios (fake Business Central data)

With `BC_MODE=fake`, `scripts\sync_bc.ps1` copies this data into the database. It lives in
`backend\app\integrations\bc\fake.py`. Each purchase order is one test scenario; the
vendor order number on the PO (`SP-TEST-A` … `SP-TEST-I`) names it. All GSTINs, PANs and bank
accounts are made up (IFSC `SPTB…` = "Smart Payables Test Bank", not a real bank).

Our company: **Smart Payables Test Co**, GSTIN `27AABCS1234K1ZG` (Pune, Maharashtra) and
`29AABCS1234K1ZC` (Bengaluru, Karnataka).

## Vendors

| No. | Name | State | GSTIN | Bank (last 4) | Used for |
|---|---|---|---|---|---|
| SP-V001 | Apex Steel Supplies | Gujarat | 24AAACA5678M1ZD | 9087 | Inter-state (IGST), worked example, bank-change fraud |
| SP-V002 | Pune Fasteners Pvt Ltd | Maharashtra | 27AADCP4321Q1Z3 | 2345 | Intra-state (CGST + SGST), clean match, price variance, duplicates |
| SP-V003 | Bright IT Services Pvt Ltd | Karnataka | 29AAFCB8765R1ZL | 6789 | Services (SAC), no goods receipt, later TDS 194J |
| SP-V004 | Shree Packaging Industries | Gujarat | 24AAKCS1357P1ZV | 1100 | MSME vendor: 45-day payment rule |
| SP-V005 | Deccan Traders | Maharashtra | 27AAHFD2468L1Z3 | 5566 | GSTIN shown as cancelled by the fake GST portal: ITC risk |

## Purchase orders (one per scenario)

| Scenario | PO | Vendor | What's on it | Receipts | What it tests | Phase |
|---|---|---|---|---|---|---|
| A | PO-1001 | Apex Steel | 1000 kg rod @ 60, 50 plates @ 1200 | GRN-501 (600 rod, 40 plates), GRN-502 (400 rod) | Worked example: invoice ₹1,27,440 (₹1,08,000 + 18% IGST) for what was received; 10 plates never arrived | A6 |
| B | PO-1002 | Pune Fasteners | 500 bolts @ 12 | GRN-611 (500) | Clean 3-way match, CGST 9% + SGST 9% → auto-approve under ₹1 lakh | A6, A7 |
| C | PO-1003 | Pune Fasteners | 300 bolts @ 12 | GRN-612 (300) | One invoice covering two POs (B + C) | A6 |
| D | PO-1004 | Bright IT | 40 hours IT support @ 1500 | none | Service PO: 2-way match; invoice before work is confirmed → "missing receipt" | A6 |
| E | PO-1005 | Apex Steel | 200 kg rod @ 60 + freight ₹2,500 (G/L 50200) | GRN-801 | Item line plus a G/L (non-stock) line on one invoice | A6 |
| F | PO-1006 | Pune Fasteners | 1000 bolts @ 12 | GRN-802 (1000) | Invoice at ₹12.50: price variance above the 2% tolerance → debit note | A6, A7 |
| G | PO-1007 | Pune Fasteners | 500 nuts @ 5 | GRN-803 (500, **already invoiced**) | Everything already billed: a new invoice is a duplicate / over-billing | A5, A6 |
| H | PO-1008 | Shree Packaging | 2000 cartons @ 18 (HSN 481910, GST 5%) | GRN-804 (2000) | MSME vendor: payment due within 45 days, escalation | A8 |
| I | PO-1009 | Deccan Traders | 20 plates @ 1150 | GRN-805 (20) | Vendor GSTIN cancelled → GST exception, ITC on hold | A5, A8 |
| J | PO-1010 | Apex Steel | 15,000 kg rod @ 62 | GRN-806 (15,000) | Large invoice (Rs 10,97,400): the finance head approves | A7 |

Bank-change fraud (Apex Steel): an invoice with a bank account other than …9087 → critical
exception for the vendor master team (A5).

## Sample invoices (A4)

`scripts\make_samples.ps1` writes these PDFs to `samples\invoices\` (they are also in the
repository). Upload them on the Invoices tab: the fake AI reads each one exactly as printed,
except the poor scan, which it reads badly on purpose. Made by `backend\app\samples\invoices.py`.

| File | Vendor | Invoice | Total (Rs) | Tests |
|---|---|---|---|---|
| A_Apex_INV-2026-778.pdf | Apex Steel | INV/2026/778 for PO-1001 | 1,27,440 | Worked example, IGST, matches both GRNs |
| BC_PuneFasteners_PF-1150.pdf | Pune Fasteners | PF/26-27/1150 for PO-1002 + PO-1003 | 11,328 | Clean, CGST + SGST, one invoice for two POs, auto-approve |
| D_BrightIT_BIT-0412.pdf | Bright IT | BIT/0412 for PO-1004 | 70,800 | Services (SAC 998313), billed to our Bengaluru GSTIN, no receipt yet |
| E_Apex_INV-2026-801.pdf | Apex Steel | INV/2026/801 for PO-1005 | 17,110 | Item line + freight line |
| F_PuneFasteners_PF-1163.pdf | Pune Fasteners | PF/26-27/1163 for PO-1006 | 14,750 | Rate 12.50 vs PO 12.00: price variance |
| G_PuneFasteners_PF-1170.pdf | Pune Fasteners | PF/26-27/1170 for PO-1007 | 2,950 | Already invoiced in BC: over-billing |
| H_ShreePackaging_SPI-2291.pdf | Shree Packaging | SPI/2291 for PO-1008 | 37,800 | Cartons at 5% GST (since 22-09-2025), MSME vendor, 45-day due date |
| I_DeccanTraders_DT-118.pdf | Deccan Traders | DT-118 for PO-1009 | 27,140 | GSTIN cancelled (A5) |
| X_Apex_INV-2026-812_new_bank.pdf | Apex Steel | INV/2026/812 for PO-1001 | 14,160 | New bank account (…4433) + bills the 10 plates never delivered |
| X_Apex_INV-2026-778_resent.pdf | Apex Steel | INV/2026/778 again | 1,27,440 | Same invoice, different file: marked **Duplicate** |
| X_PuneFasteners_PF-1151_near_duplicate.pdf | Pune Fasteners | PF/26-27/1151 for PO-1002 + PO-1003 | 11,328 | Same amount and date as PF/26-27/1150: likely duplicate (A5) |
| X_PuneFasteners_PF-1175_wrong_rate.pdf | Pune Fasteners | PF/26-27/1175 for PO-1006 | 2,688 | Bolts at 12% GST instead of 18%: GST rate exception (A5) |
| X_PuneFasteners_scan_blurry.pdf | Pune Fasteners | PF/26-27/1187 | 1,416 | Poor scan: date missing, GSTIN and number misread, low confidence |
| X_Apex_INV-2026-830_large.pdf | Apex Steel | INV/2026/830 for PO-1010 | 10,97,400 | Over Rs 10 lakh: Meera (finance head) approves (A7) |
| X_ShreePackaging_quotation.pdf | Shree Packaging | Quotation Q-2026-077 | — | Not an invoice |
| IMP_HamburgPrecision_HPT-2026-0098.pdf | Hamburg Precision Tools (import, SP-V006) | 50 end mills at USD 42 | PO-1011 | B4: USD, no GST; needs the exchange rate, then the Bill of Entry |
| RCM_GaneshRoadlines_SGR-0311.pdf | Shree Ganesh Roadlines (transporter, SP-V007) | Road freight Rs 8,000, no GST | PO-1012 | B4: reverse charge, we pay 5% = Rs 400 |
| HW_ShreePackaging_SPI-2305_handwritten.pdf | Shree Packaging | 500 cartons | PO-1013 | B4: handwritten bill, every value checked |

Each vendor prints dates differently (12-11-2026, 12/11/2026, 12 Nov 2026, 12.11.2026,
12-Nov-26), which tests our date reading. Any other PDF you upload comes back empty from the
fake AI, so you can try manual entry.

## What validation (A5) finds

| Sample | Result | Goes to |
|---|---|---|
| A, BC, D, E, F, G, H, corrected blurry scan | Validated (F and G are A6 matching problems) | — |
| I (Deccan Traders) | GST: GSTIN cancelled on 31-10-2026 | Neha (tax), high, 48 h |
| X-BANK | Bank change (…4433 vs …9087), payment hold; penny drop says R K ENTERPRISES | Rahul (vendor master), critical, 24 h |
| X-DUP | Exact duplicate of INV/2026/778 (found at upload) | Kavita (AP manager) |
| X-NEARDUP | Likely duplicate of PF/26-27/1150 (95%) | Kavita (AP manager) |
| X-RATE | GST rate 12% charged, HSN 7318 is 18% | Neha (tax) |

The fake GST portal says every GSTIN is active except Deccan Traders (cancelled). The fake
bank (penny drop) knows the vendors' BC accounts and the X-BANK account (held by
"R K ENTERPRISES").

## What matching (A6) finds

| Sample | Match | Goes to |
|---|---|---|
| A, BC, E, H, I | Matched (A: rod from GRN-501 + GRN-502; BC: 500 to PO-1002, 300 to PO-1003; E: freight to the PO's freight line) | Ready for approval |
| D | Not received on PO-1004 | Ravi (stores): wait for receipt, then `fake_bc.ps1 receive PO-1004 40` + sync → matched |
| F | Price +4.17% (Rs 500) over 2% | Anita (purchase): accept or debit note (Rs 590 incl. GST) |
| G | All 500 nuts already invoiced in BC | Ravi (stores) |
| X-NEARDUP | PF/26-27/1150 already claimed all the bolts | Ravi (stores) |
| Blurry scan | Finds PO-1006 itself; nothing left if F was matched first | Ravi (stores) |

## What approvals and posting (A7) do

| Sample | Approval | Then |
|---|---|---|
| BC, D (after the receipt), E, H | Automatic (strictly clean, under Rs 1 lakh) | Posted in BC |
| A (Rs 1,27,440) | Suresh | Posted |
| I (GST waived), F (price difference) | Suresh (not strictly clean) | Posted |
| F's debit note DN/26-27/0001 (Rs 590) | Kavita | Credit memo posted after F; net payable Rs 14,160 |
| X-BIG (Rs 10,97,400) | Meera | Posted |
| G | Reject suggested (nothing could be matched) | Rejected |

## What ITC and MSME (A8) find

GSTR-2B (fake GST portal), November 2026, 27AABCS1234K1ZG:

| Invoice | Result |
|---|---|
| A, BC, F, H, X-BIG | Matched |
| E (INV/2026/801) | Amount differs: Apex reported taxable Rs 14,000 (tax difference Rs 90): ITC at risk |
| I (DT-118) | Not in 2B (Deccan's GSTIN is cancelled): ITC at risk |
| PF/26-27/1199 | Not in our books (never received) |
| G, X-RATE, X-LOW | Not in our books: ours are rejected / still in exception (shown on the row) |

December 2026: D (BIT/0412, 29AABCS1234K1ZC) appears (filed late: November's "not in 2B"
closes by itself); Pune Fasteners' credit note PF/CN/26-27/014 (Rs 590) links to our debit
note on F.

MSME: H (SPI/2291, Shree Packaging, micro, 30 days from the receipt) and D (Bright IT, small,
30 days) get pay-by dates; Deccan Traders is a trader (not covered). Due within 7 days: an
"MSME payment due" exception for Meera. `scripts\fake_bc.ps1 pay SPI/2291`, then a sync:
paid, the exception closes.

## Workbench (B2): try it on the screen

| Try | How | Expect |
|---|---|---|
| Per-line decision | F → Resolve the differences → Price: "Pay the PO rate" → Save (as Anita or Kavita) | price_variance closes; debit note Rs 590 at approval |
| Wrong team | Same, as Ravi (stores) | "this difference belongs to the purchase team" |
| Extra charge | Open A (or any matched invoice in review), add a line "Loading charges", SAC 996719, Rs 3,000; submit | `Extra charge` difference (over 2% / Rs 1,000) → purchase decides pay / don't pay |
| Small charge | Same with Rs 500 | Accepted automatically (within the charge tolerance) |
| Transporter freight | Add "Freight charges" Rs 5,000 → Spread as a charge → Find `GRN-501` → tick both lines → By value | Rs 2,142.86 + Rs 2,857.14 on GRN-501's rod and plates; the line is no longer matched |
| Choose receipts | A, line 1 → Choose receipts… → 400 from GRN-502, 600 from GRN-501 | Matched again, "manual" |
| Tonnes vs kg | Change A line 1 to qty 1, unit MT, rate 60,000 | Note "1 MT = 1000 KG (rate 60000 per MT = 60 per KG)"; matched |

## Validations, reasons, ageing (B3): try it on the screen

| Try | How | Expect |
|---|---|---|
| Another vendor's PO | Upload a sample, correct its PO reference to `PO-1002` (not this vendor's), submit | "PO problem" exception for Purchase (Anita) |
| Future date | Correct the invoice date to next week, submit | "Invoice date" exception for Accounts (Kavita) |
| Billed to the wrong GSTIN | Correct the place of supply to 29 on an Apex invoice (delivered to PUNE = 27) | GST exception for Tax (Neha) |
| Bills without PO | Vendors tab → tick "Bills without PO" for Shree Packaging; an invoice without a PO number passes | No PO problem |
| Close with a reason | Open an exception → Reason → "PO raised or corrected in BC" → Resolved | Closed; the Closed list shows the reason |
| Pass on | Exception → Pass on → Stores, Ravi, "Was it received?" | Ravi's queue; "Who held it" shows Purchase then Stores |
| Ageing | Exceptions → Ageing → Download CSV | Buckets per team and type; hours per team |

D (Bright IT) is billed to the Bengaluru GSTIN and PO-1004 is for the Bengaluru office (BLR),
so its place of supply passes.

## Vendor types (B4a): try it on the screen

Run a sync first (new vendors SP-V006, SP-V007 and PO-1011..1013), then `scripts\make_samples.ps1`.

| Try | How | Expect |
|---|---|---|
| Import | Upload IMP. Submit → "enter the exchange rate"; type 84.25 in Exchange rate; submit | Tax exception "link the Bill of Entry". As Neha: Bill of Entry box → 4471901, 2026-11-19, INNSA1, 177000, 17700, 1770, 35395 → Save → checked again, the exception closes |
| Reverse charge | Upload RCM, submit | "Reverse charge: we pay GST of Rs 400 ourselves"; no GST exception |
| Handwritten | Upload HW | Yellow "Handwritten bill" banner; values amber |
| Composition / unregistered | In BC set a vendor's GST Vendor Type, sync, upload one of its invoices with GST | GST exception "can't charge GST" |

## Division / Location and learning (B4b): try it on the screen

Samples already uploaded can't be uploaded again (same file). For new tests make fresh copies
with new invoice numbers: `scripts\make_samples.ps1 -Copy BC,F,G,X-RATE` (in
`samples\invoices\copies`).

| Try | How | Expect |
|---|---|---|
| Location per line | An invoice waiting for approval (or in exception with a match) → Resolve the differences → line → Location / Division… → Back to automatic | "Location · Division: PUNE · AUTO … (from the receipt)" |
| Change it | Same line → BLR, PROJ → Set for the whole line | "(set by a person)"; Back to automatic → PUNE again |
| Vendor default | Vendors → SP-V002 → Default PUNE / AUTO → Save; then a Pune Fasteners invoice whose line isn't matched → Back to automatic | "PUNE · AUTO (vendor default)" |
| Learning | Upload the copies of BC, F, G; on each change line 1's UOM from PCS to NOS | Vendors → SP-V002: "Unit (lines) PCS → NOS, 3×, applied by itself" |
| Learned value | Upload the copy of X-RATE | UOM NOS, amber, ↶ button; ↶ → PCS, the lesson is "off" |

## Sending to BC (B6a): try it with your sandbox

First do the BC setup in `docs\bc_posting.md` and `scripts\bc_posting_check.ps1` (no errors).
Use fresh copies: `scripts\make_samples.ps1 -Copy BC`.

| Try | How | Expect |
|---|---|---|
| Create | `switch_env.ps1 bc`, upload the copy of BC, let it be approved (auto, under ₹25,000) | Status **Created in BC**; in BC a purchase invoice for Pune Fasteners with the vendor invoice no., lines from the receipts DC-611 and DC-612, location PUNE |
| Post in BC | Open it in BC → Statistics (GST 1,728) → Post; then `scripts\sync_bc.ps1` | Status **Posted**, BC's posted no. shown; no GST exception |
| GST different | Before posting, change a line's GST Group Code in BC; post; sync | Posted, plus a **GST** exception for Tax with both amounts |
| Hold | Put a payment hold on an approved invoice before it is sent | BC's invoice has On Hold = SPH |
| Not yet | A USD import (sample IMP) approved | Sending waits: "imports in a foreign currency are sent to BC from B6b on" |

## TDS, credit memos, imports (B6b): try it on the screen (fake BC)

`scripts\switch_env.ps1 fake`, fresh copies: `scripts\make_samples.ps1 -Copy D,E,F,IMP`.

| Try | How | Expect |
|---|---|---|
| TDS suggested | Upload the copy of D (Bright IT, IT support ₹60,000) → open it | **TDS** box: line 1 "1026 · Fees for technical services · 2%", *suggested*; expected TDS ₹1,200 |
| Tax changes it | Log in as neha@example.com (Tax) → same invoice → choose 1027 | "set by Tax", expected ₹6,000; ↶ → back to 1026 |
| Freight on goods | Upload the copy of E | Rod: No TDS; Freight: 1024 contractor 2% (₹50) |
| Credit memo | Copy of F → Resolve the differences → price → Debit note → approve invoice and debit note | Debit notes tab: posted, BC credit memo PPCM-… |
| Import | Copy of IMP → exchange rate 84.25 → Bill of Entry (as in B4a) → approve | Posted; the fake BC also got a customs-duty invoice (PPI-CD-…) for basic duty + surcharge |

With your BC sandbox (after the setup in `docs\bc_posting.md` 8–11), repeat D, F and IMP with
`switch_env.ps1 bc`: BC's purchase invoice has the TDS Section Code on the line; the credit memo
is applied to the posted invoice; the USD invoice uses BC's rate (more than 2% off → an
exchange-rate exception for the AP manager); the customs vendor gets an invoice for the duty.

## Invoices by email: try it with the fake mailbox

Set `MAIL_PROVIDER=fake` in `backend\.env` (fake environment), restart the worker and the API.

| Try | How | Expect |
|---|---|---|
| An invoice by email | `scripts\fake_mail.ps1 BC` → Email intake → **Check mailbox now** | Email *processed*, file *accepted* → invoice; on the Invoices tab a new invoice whose screen says "Received by email from billing@punefasteners.example" |
| Logo and a wrong file | `scripts\fake_mail.ps1 F -Logo -Bad invoice.pdf.exe` | F accepted; logo.png *ignored*; invoice.pdf.exe *refused* (not a real PDF) |
| Nothing to read | `scripts\fake_mail.ps1 -Bad statement.xlsx` | Email *rejected*, moved to Rejected |
| Unknown sender | `scripts\fake_mail.ps1 D -From someone@gmail.com` | "unknown sender"; on the invoice a warning banner and the check *email_sender* = warn |
| Same file twice | `scripts\fake_mail.ps1 E -Original`, twice | Second email: the file is *duplicate*, nothing read again; the email is *rejected* ("Already received, nothing new: … as invoice …") |

## Notifications: try it with the fake sender

Set `NOTIFY_PROVIDER=fake` and `NOTIFY_TEST_RECIPIENT=you@yourdomain.com`, restart the worker
and the API. Emails are saved in `backend\mailbox\Sent`; the Notifications tab lists them.

| Try | How | Expect |
|---|---|---|
| Test email | Notifications → pick *Tax team* → **Send a test email** | A row "For team: Tax team", *sent*, meant for neha@… → sent to you; subject `[SP TEST → Tax team] Test email from Smart Payables` |
| A new invoice | Upload sample A | *New invoice to review* for the AP team |
| Waiting for approval | Sample A (₹1,27,440) after review | *Waiting for approval* for **Approvers** (Suresh, Meera); the button opens that invoice |
| Decided | Approve it as Suresh | *Approval decided* "Approved: invoice …" for the AP team |
| Exception | Sample X-BANK (new bank account) | *Exception opened* for the **Vendor master team** (bank change), subject `[SP TEST → Vendor master team] Action needed: bank change …` |
| Passed on | As Kavita (AP manager): Exceptions → pass it to Purchase with a note | *Exception passed on* for the **Purchase team**, with your note |
| Filter | Notifications → team *Tax team* | Only the Tax team's emails |
| Off | `NOTIFY_PROVIDER=none` | Rows still appear, *skipped* "Notifications are off" |

## Changing the data in tests

```python
fake = FakeBcClient()
fake.update(BcEntity.VENDORS, ("SP-V001",), displayName="Apex Steel Ltd")   # edit
fake.add(BcEntity.PURCHASE_RECEIPTS, {...})                                 # new record
fake.remove(BcEntity.PURCHASE_ORDERS, ("PO-1004",))                         # deleted in BC
```

Each change gets a later `lastModifiedDateTime`, so a "changes only" sync picks it up, just as
with real BC.
