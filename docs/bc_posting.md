# Sending approved invoices to Business Central (B6a)

Once an invoice is approved, the worker's `outbox.send` job sends it to BC through the
connector (version 1.4.0.0). What happens next depends on `ERP_POST_MODE` in `.env.bc`:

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

Not yet in B6a (comes with B6b): debit notes as credit memos, TDS, foreign currency and imports
(Bill of Entry). These are refused with a clear message and the invoice waits.

Sending twice never creates two invoices: each request carries a key, and BC answers with the
first result. A failed request is retried as a new request with the current data.

## Setup in BC (once, company `Smart Payables Test Co`)

Do 1–6 before switching `.env.bc` to sending. The shared sandbox is also used by your
colleague: agree who does it.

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

### 6. Publish connector 1.4.0.0 and give the app posting rights

1. Publish `bc-extension` version **1.4.0.0** (`docs\bc_connector.md`). Only from the up-to-date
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
```

### 8. Check

```powershell
scripts\switch_env.ps1 bc
scripts\bc_posting_check.ps1
```

Or in the app: **BC sync → Check BC setup for posting**. Every line should be `ok` (or `info`).
An `error` says what to fix; a `warning` (e.g. an item without HSN) only affects invoices with
that item.
