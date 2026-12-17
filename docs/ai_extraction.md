# Reading invoices with Azure Document Intelligence (A4d, B1)

The app reads uploaded invoices either with the **fake** reader (our sample PDFs only, free,
used by tests) or with **Azure AI Document Intelligence** (any PDF, scan or photo).

```
Invoice file
 ├─ 1. Azure, one call: Layout (default) or the invoice model, with the free add-ons
 │      key-value pairs and barcodes. Only the first AZURE_DI_MAX_PAGES pages are read.
 ├─ 2. Our rules (app/ai/interpret.py): GSTINs, CGST/SGST/IGST, HSN, place of supply,
 │      invoice no., date, totals, line items, PAN
 ├─ 3. Invoice model only: Microsoft's fields as a second opinion (fill / confirm / amber)
 ├─ 4. E-invoice QR: values compared with the page; signature checked (EINVOICE_QR_KEYS)
 ├─ 5. Vendor: GSTIN -> PAN -> name (never the bank account)
 └─ 6. Review screen: every value shows where it came from; doubtful ones are amber/red
```

Every Azure answer is saved next to the invoice file, so it can be read again later
(`scripts\ai_replay.ps1`) without paying for a new call.

## 1. Settings

In `backend\.env.fake` or `backend\.env.bc` (then `scripts\switch_env.ps1 fake|bc` and restart
`scripts\dev.ps1`):

| Setting | Value |
|---|---|
| `AI_PROVIDER` | `azure` (or `fake` for the samples) |
| `AZURE_DI_ENDPOINT` | Azure portal → your Document Intelligence resource → **Keys and Endpoint** → Endpoint |
| `AZURE_DI_KEY` | same page → **KEY 1**. Never paste it in chat, e-mail or Git |
| `AZURE_DI_MODEL` | `prebuilt-layout` (default) or `prebuilt-invoice` (same output plus Microsoft's invoice fields, same price per page) |
| `AZURE_DI_MAX_PAGES` | pages read per file (default 10). Longer files: only the first pages, with a note |
| `AZURE_DI_DAILY_PAGE_CAP` | Azure pages per day (default 200, 0 = no limit). Over it, documents wait and are read the next day |
| `EINVOICE_QR_KEYS` | file or folder with the IRP public keys (section 3). Empty = the QR is read but its signature isn't checked |

After changing `pyproject.toml` (B1 adds `cryptography` and `pypdf`): `cd backend; uv sync`.

## 2. Which model: Layout or Invoice?

Both return the same page reading (text, tables, positions, key-value pairs, QR). The invoice
model adds Microsoft's own invoice fields, which we use **only as a second opinion**:

- our rules found nothing → Microsoft's value is used, shown amber
- same value → ours stays, a bit more trusted
- different value → ours stays, turned amber, Microsoft's reading in the hover text

GSTINs, GST amounts, HSN and place of supply always come from our rules. The pilot (section 4)
shows which model needs fewer corrections on your invoices; switching is the one setting.

## 3. E-invoice QR signature

The QR on an e-invoice is signed by the Invoice Registration Portal (IRP). With the IRP's
public key the app checks that nobody changed it:

- **verified**: badge "e-invoice QR signature verified", QR values trusted
- **invalid**: badge in red, QR values shown red, a **high** GST exception
- **not checked** (no key set): QR values used, at most 90% confidence

Keys: the e-invoice portal and the IRP documentation publish the public key for verifying
signed QR codes; every IRP has its own and they may change. Save each key as a file in one
folder (e.g. `D:\sp-keys\einvoice\`): a `.pem` / `.cer` / `.crt` file, or a `.txt` with the
base64 text as published (`MIIBIjANBgkqh...`). Then `EINVOICE_QR_KEYS=D:\sp-keys\einvoice`.

E-invoice required: tick **E-Invoice Applicable** on the vendor card in BC (connector 1.1,
group "MSME and e-invoicing"). An invoice from that vendor without IRN gets an exception.

## 4. Pilot: how well does it read *your* invoices?

1. Put 10–20 real invoices in a folder, e.g. `D:\pilot` (mask confidential data): digital
   PDFs, scans, a phone photo, an e-invoice with QR, a handwritten one.
2. `scripts\ai_pilot.ps1 -Folder D:\pilot -Template` writes `D:\pilot\expected.csv`.
3. Open it in Excel and type the right value for each invoice and field (leave a field empty
   to skip it; `line_count` = number of item lines). Save as CSV.
4. `scripts\ai_pilot.ps1 -Folder D:\pilot` reads every invoice with **both** models and prints:

```
field                      prebuilt-layout        prebuilt-invoice
invoice_no                      90% (0)                 95% (0)
grand_total                     85% (1)                 85% (0)
...
Totals
  prebuilt-layout    180 values: correct 82%, false alarms 9, caught 21, SILENT ERRORS 2
```

- **correct**: green and right (nobody needs to look)
- **false alarms**: right but amber (a person looks for nothing)
- **caught**: wrong or missing, and amber/red (a person fixes it)
- **SILENT ERRORS**: wrong but green. Must be 0; the report lists each one

Every value is in `D:\pilot\pilot_report.csv`. Azure answers are kept in `D:\pilot\_azure\`,
so running it again (after a rule change) is free; `-Fresh` calls Azure again.
Cost: each invoice is read once per model (2 calls per invoice for both models).

## 5. Checking a rule change on real invoices

`scripts\ai_replay.ps1` reads the saved Azure answers of the latest invoices again with
today's rules and lists what would read differently. Read-only and free.

## 6. When something goes wrong

| Message (Jobs tab / document "failed") | What to do |
|---|---|
| Azure refused the key (401) | check `AZURE_DI_KEY` and `AZURE_DI_ENDPOINT` |
| Azure doesn't know model ... (404) | `AZURE_DI_MODEL` spelled wrong, or wrong endpoint |
| Azure is busy ... (429) | free tier limit or too many calls: retried automatically |
| Azure daily page limit reached | waits until tomorrow; raise `AZURE_DI_DAILY_PAGE_CAP` if needed |
| EINVOICE_QR_KEYS: ... doesn't exist | fix the path, or leave it empty |


## Per-vendor learning (B4b)

Every correction on the review screen is remembered for the vendor and the field
(`vendor_lesson`): "on Pune Fasteners invoices, UOM 'PCS' is 'NOS'", "place of supply not
printed: 27". When that vendor's next invoice is read:

- the same change made on **1-2** invoices: a hint next to the field ("last time changed to …")
- on **3 or more**: applied by itself, marked **learned**, kept amber, with an undo button (↶)
  next to the box; undoing switches the lesson off

Only labels, codes and fixed values are learned (vendor/our GSTIN, place of supply, IFSC,
currency, reverse charge; unit, HSN/SAC and item code on lines), never amounts, rates,
quantities, numbers or dates. Lessons are per vendor. Vendors tab → click a vendor number:
the lessons (seen, applied, on/off, **Forget**) and how many of its invoices needed no
correction (the basis for "skip review for this vendor" later; not switched on).
