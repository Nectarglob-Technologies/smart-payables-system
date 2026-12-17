# Sending approved invoices to Business Central (B6a, B6b)

Once an invoice is approved, the worker's `outbox.send` job sends it to BC through the
connector (version 1.5.0.0; 1.4 for B6a). What happens next depends on `ERP_POST_MODE` in `.env.bc`:

| Mode | In BC | Status in Smart Payables |
|---|---|---|
| `create` (default) | A **purchase invoice** is created and left open. An accountant checks it and posts it in BC. | **Created in BC** (`in_erp`). The next sync sees the posted invoice and sets it to **Posted**. |
| `post` | The purchase invoice is created **and posted** straight away. | **Posted** |

Start with `create`. Switch to `post` only after a few weeks of invoices that the accountants
posted without changes.

What the purchase invoice contains:

- Vendor, vendor invoice no., **document date = invoice date**, **posting date = approval date**
  (India time), due date.
- Lines matched to a receipt are brought in with BC's own **Get Receipt Lines**, so BC marks the
  receipt as invoiced. Quantity and unit cost are those of the invoice.
- Other lines as item or G/L lines, with HSN/SAC and GST group.
- **GST is calculated by BC's tax engine**; we don't send tax amounts.
- Location and dimensions (division, department) per line: the ones you set in the workbench,
  otherwise the receipt's.
- Charges on the invoice (freight, packing) as an **item charge** spread over the receipt lines
  (`BC_ITEM_CHARGE_NO`), or as a G/L line when there is nothing to spread over
  (`BC_CHARGE_GL_ACCOUNT`).
- **On Hold** (`SPH`) when the invoice has an open payment hold.

**GST check after posting.** When BC has posted the invoice, we read BC's GST (Detailed GST
Ledger) and compare it with ours. More than ₹1 apart → a **GST** exception for Tax, with both
amounts. The invoice stays posted; Tax corrects it in BC (credit memo or GST adjustment).
In `create` mode the accountant can still compare before posting: BC shows the GST on the
invoice's statistics.

## Debit notes become credit memos (B6b)

An approved debit note goes to BC as a **purchase credit memo**, applied to the vendor's posted
invoice, as soon as that invoice is posted (in `create` mode: after the accountant has posted
it). `ERP_POST_MODE` works the same way: in `create` mode the debit note shows **created in BC**
until the accountant posts the credit memo; the next BC sync then sets it to **posted**.

Each credit memo line reverses what the invoice booked:

| Difference | Credit memo line |
|---|---|
| Price, on goods received | Item charge `BC_ITEM_CHARGE_NO` on the same receipt lines (lowers their cost) |
| Quantity billed but not received / already invoiced, line not ordered | G/L line on `BC_DIFFERENCE_GL_ACCOUNT` |
| Charge not accepted | The same item charge spread, or the G/L account the invoice used |
| Service lines (no receipt) | The line's G/L account |

The invoice itself books quantity that was not received (and is recovered by a debit note) on
`BC_DIFFERENCE_GL_ACCOUNT` too, not as stock; the credit memo clears that account again.
BC's GST on the posted credit memo is compared with the debit note's: more than ₹1 apart → a
GST exception for Tax.

If BC asks for a **Reference Invoice No.** when posting the credit memo (India GST), the
accountant fills it in BC (the posted invoice no. is on the credit memo's Applies-to Doc. No.).

## TDS (B6b)

TDS is the tax we deduct when we pay the vendor. Since 1 April 2026 it falls under **section 393
of the Income-tax Act, 2025** (it replaced the 194-series of the 1961 Act); each kind of payment
has a 4-digit payment code.

- The rule table **tds_sections** (Rules tab) suggests a section for each line, by SAC code and
  by whether the vendor is an individual/HUF (the 4th letter of the PAN, P or H) or not:

  | SAC | Section (code) | Rate | Was |
  |---|---|---|---|
  | 998311, 998312 (consulting), 99832x/99833x (architecture, engineering), 9982 (legal, accounting) | 1027 professional services | 10% | 194J(b) |
  | other 9983, 9984 (IT, technical) | 1026 technical services | 2% | 194J(a) |
  | 9954, 9985, 9987, 9988, 9965–9968 (works, support services, repairs, job work, transport) | 1023 (individual/HUF) / 1024 (others) contractor | 1% / 2% | 194C |
  | 9973 (renting machinery) | 1008 rent: plant and machinery | 2% | 194I(a) |
  | 9972 (renting property) | 1009 rent: land, building | 10% | 194I(b) |
  | 9961, 9962 (commission) | 1006 commission | 2% | 194H |
  | goods (HSN not starting with 99) | none | | |

  The rates are for showing the expected TDS only. Change the table to your company's practice
  (e.g. add a row for TDS on purchase of goods, or move IT services to 1027).
- **Tax can change** the section of each line on the invoice's review screen (**TDS** box), set
  "No TDS", or go back to the suggestion (↶), until the invoice is approved.
- We send **only the section** to BC (purchase line field *TDS Section Code*). **BC calculates
  the amount**: it knows the vendor's totals for the year and the thresholds (e.g. ₹30,000 per
  contract / ₹1 lakh a year for contractors, ₹50,000 a year for professional fees).
- A vendor **without a PAN** gets a warning: BC deducts 20%.
- After posting we compare BC's TDS with ours. BC deducting **nothing** is fine (below the
  threshold). A **different** amount → a **TDS** exception for Tax.
- Not covered: imports and other payments to non-residents (no suggestion), lower-deduction
  certificates. Tax handles those in BC.

The **section codes in the rule table must be the codes on BC's TDS Sections page**. The table
uses the new payment codes (1023, 1026, …). If your BC uses other codes (e.g. Microsoft's own
or the old 194C), either change the rule table or add the codes in BC. The setup check lists
the ones missing in BC.

## Imports and foreign currency (B6b)

- A USD invoice goes to BC **in USD**. **BC's exchange rate** on the posting date is used (page
  *Currencies* → *Exch. Rates*). More than **2%** away from the rate on the invoice → an
  **exchange rate** exception for the AP manager (a warning; the invoice is created anyway).
- The **Bill of Entry** you entered (B4a) goes onto the BC invoice (*Bill of Entry No., Date,
  Value*). Its assessable value and customs duty are spread over the lines (*GST Assessable
  Value*, *Custom Duty Amount*), from which BC calculates the IGST on the import. After posting,
  BC's IGST is compared with the IGST paid on the Bill of Entry.
- The **customs duty** (basic duty + social welfare surcharge) is owed to customs, not to the
  supplier. A **separate purchase invoice** to the customs vendor (`BC_CUSTOMS_VENDOR_NO`) is
  made, with one item charge (`BC_CUSTOMS_CHARGE_NO`) spread over the goods received, so the
  duty adds to their cost. Its vendor invoice no. is the Bill of Entry no.
- No TDS suggestion on imports (payments to non-residents are Tax's call in BC).

Sending twice never creates two invoices: each request carries a key, and BC answers with the
first result. A failed request is retried as a new request with the current data.

## Setup in BC (once, company `Smart Payables Test Co`)

Do 1–6 before switching `.env.bc` to sending, and 8–11 for B6b. The shared sandbox is also
used by your colleague: agree who does it.

### 1. Local currency INR

Page **General Ledger Setup** → **LCY Code** = `INR` (the demo company comes with `GBP`).
Check that currency `INR` exists on page **Currencies**; if BC refuses because there are
already entries, tell the team: then we create a fresh company from `SP Template`.

### 2. Number series

Page **Purchases & Payables Setup** → **Invoice Nos.** and **Posted Invoice Nos.** must have a
number series with **Default Nos.** on, and the series must have a line with a start date on or
before today. Also check **Ext. Doc. No. Mandatory** is on (we always send the vendor's invoice
no.).

### 3. GST

Follow `docs\bc_gst_setup_checklist.md` (states, registrations, GST groups, HSN/SAC, rates).
For posting, also check:

- Every **location** used on receipts (the test data uses `PUNE`) has its **State Code** and **GST
  Registration No.**
- Every **item** and the freight **G/L account** has a **GST Group Code** and **HSN/SAC Code**.
- The GST group for freight (`SP-S18` or your own) has **GST Credit = Availment**.

### 4. Item charge for freight

Page **Item Charges**: make sure there is one, e.g. `P-FREIGHT` "Freight", with
**Gen. Prod. Posting Group**, **GST Group Code** and **HSN/SAC Code** filled in. Put its code in
`BC_ITEM_CHARGE_NO`.

### 5. G/L account for other charges

A direct-posting G/L account, e.g. `SP-FREIGHT` "Freight Inward" (the test data creates it).
Put it in `BC_CHARGE_GL_ACCOUNT`.

### 6. Publish connector 1.5.0.0 and give the app posting rights

1. Publish `bc-extension` version **1.5.0.0** (`docs\bc_connector.md`). Only from the up-to-date
   folder: the shared sandbox must never get an older version.
2. Page **Microsoft Entra Applications** → the backend's app → **User Permission Sets**, company
   `Smart Payables Test Co`, add:

   | Permission set | Why |
   |---|---|
   | `SP CONNECTOR POST` | The posting request API and the tables it writes |
   | `D365 PURCH DOC, POST` | Create and post purchase invoices (in a sandbox `D365 BUS FULL ACCESS` also works) |

   Keep `SP CONNECTOR READ` and `D365 READ`.

### 7. Settings in `.env.bc`

```
ERP_POST_MODE=create
BC_ITEM_CHARGE_NO=P-FREIGHT
BC_CHARGE_GL_ACCOUNT=SP-FREIGHT
BC_DIFFERENCE_GL_ACCOUNT=SP-DIFF
BC_CUSTOMS_VENDOR_NO=SP-CUSTOMS
BC_CUSTOMS_CHARGE_NO=P-CUSTOMS
```

(The last three are for B6b; see 8–11.)

### 8. TDS (B6b)

- Page **Company Information** → **T.A.N. No.** (a test TAN such as `PNES12345E`).
- Page **TDS Sections**: the codes of the rule table: `1023`, `1024`, `1026`, `1027`, `1006`,
  `1008`, `1009` (description = nature of payment), each with its rates per assessee code (in
  newer BC versions on **Tax Rates** for the tax type TDS) and its account on **TDS Posting
  Setup**. Page names differ a little between BC versions: search for "TDS".
- Each service vendor: **Assessee Code** (e.g. `COM` for companies, `IND` for individuals) and
  **Allowed Sections** (e.g. Bright IT Services: `1026`, `1027`). Without an allowed section BC
  refuses the invoice ("TDS Section Code must be allowed for the vendor").

### 9. Exchange rates (B6b)

Page **Currencies** → `USD` → **Exch. Rates**: a rate with a starting date on or before the
posting date (e.g. 1 USD = 85.00 INR). This needs LCY = INR (step 1).

### 10. Customs (B6b)

- Vendor **SP-CUSTOMS** "Customs (ICEGATE)", GST Vendor Type *Exempted* (no GST on duty).
- Item charge **P-CUSTOMS** "Customs duty", with a Gen. Prod. Posting Group and **no** GST
  group (customs duty carries no GST).
- The import vendor (Hamburg Precision Tools) has **GST Vendor Type = Import** and currency USD.

### 11. G/L account for differences (B6b)

A direct-posting G/L account, e.g. `SP-DIFF` "Purchase differences recoverable", with a GST
group and HSN/SAC like the items (it carries the GST of quantity not received until the credit
memo reverses it).

### 12. Check

```powershell
scripts\switch_env.ps1 bc
scripts\bc_posting_check.ps1
```

Or in the app: **BC sync → Check BC setup for posting**. Every line should be `ok` (or `info`).
From B6b it also checks the TAN, that the rule table's TDS sections are in BC, the exchange
rates for currencies in use, and the customs settings.
An `error` says what to fix; a `warning` (e.g. an item without HSN) only affects invoices with
that item.
