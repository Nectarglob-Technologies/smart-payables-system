# Invoice intake, extraction and review (A4)

An invoice file comes in, it's read and turned into invoice data, and a person checks it.
Submitted invoices go to validation (A5).

## The flow

| Step | Who / what | Status shown |
|---|---|---|
| 1. Upload (Invoices tab, drag and drop) | AP clerk or AP manager | Reading… |
| 2. The worker reads the file with the AI (`invoice.extract` job) | `scripts\run_worker.ps1` | Reading… |
| 3. Saved as an invoice, vendor and our GSTIN looked up | system | Needs review |
| 4. Review: correct fields, add/remove lines | AP clerk or AP manager | Needs review |
| 5. Submit (blocked while there are errors) | AP clerk or AP manager | Submitted (`validating`) |

Other outcomes:

| Status | Meaning | What to do |
|---|---|---|
| Duplicate | Same vendor + invoice number + financial year already exists | Nothing to edit; AP manager can mark it "not an invoice" (A5 adds smarter duplicate decisions) |
| Not an invoice? | The AI thinks it's e.g. a quotation | AP manager: **Confirm not an invoice**; or anyone who reviews: **Enter manually** |
| Failed | The file couldn't be read (retried automatically first) | AP manager: **Read again**; or **Enter manually** |
| Submitted | Waiting for validation (A5) | AP manager can **Send back to review** |

The same file uploaded twice is refused at upload ("Already uploaded on …").

## What's stored

| Table | What |
|---|---|
| `document` | The file: name, type, fingerprint (SHA-256), where it's stored (`backend\storage\` locally) |
| `extraction_run` | Each read: provider (fake / Azure), result, error |
| `invoice`, `invoice_line` | The clean values (dates, exact Decimal amounts) |
| `extracted_field` | Per value: text as printed, clean value, confidence, position on the page, and any correction (value, who, when) |
| `audit_log` | `document.uploaded`, `invoice.field_corrected`, `invoice.submitted`, `invoice.sent_back`, … |

**Bank account numbers** printed on invoices are never stored: only a fingerprint (the same
method as for vendor accounts from BC, so A5 can compare them) and the last 4 digits.

## Reading values

`backend\app\services\invoices\normalize.py` reads Indian formats: dates day-first
(`12-11-2026`, `12/11/2026`, `12 Nov 2026`, `12-Nov-26`), amounts with Indian grouping and
currency signs (`Rs. 1,27,440.00`, `₹ 500/-`), GSTIN/IFSC without spaces.

The vendor is found by GSTIN, or else by the most similar name (if similar enough). Our
company's GSTIN on the invoice decides which registration it's billed to; vendor and buyer
states decide intra-state (CGST + SGST) or inter-state (IGST).

## Quick checks on the review screen

Errors (block Submit): invoice number, date or grand total missing.
Warnings: vendor not matched; GSTIN missing or wrong check digit; buyer GSTIN not ours; IGST on
a same-state supply (or the reverse); CGST ≠ SGST; totals or lines don't add up; qty × rate ≠
taxable; future date. Info: how many values were read with low confidence.

Field colours: green = confident (≥ 90%), orange = check it (70–90%), red = missing or
< 70%, blue = checked by a person. Hover a box to see what the AI read.

## The AI

`AI_PROVIDER=fake` (the only option for now) reads the sample invoices from
`samples\invoices\` exactly as printed (see `docs\test_scenarios.md`), with realistic
confidence and field positions; any other file comes back empty for manual entry.
Azure AI Document Intelligence (A4d, when wanted) uses the same interface: only
`AI_PROVIDER` changes.

## Permissions

| Role | Can |
|---|---|
| AP clerk, AP manager, Admin | Upload, review, correct, submit, enter manually |
| AP manager, Admin | Also: read again, confirm not an invoice, send back to review |
| Everyone else | See the list and open invoices (read-only) |
