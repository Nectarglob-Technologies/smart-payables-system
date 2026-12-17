# Validation and exceptions (A5)

When an invoice is submitted, the worker runs the `invoice.validate` job: GST, duplicate and
bank-change checks. Clean invoices show **Validated** (status `validating`, ready for matching
in A6). Failing checks become **exceptions**, routed to a team with a deadline; the invoice
shows **Exception** until they're closed, then it is checked again automatically.

## The checks

| Check | Fails when | Exception → team |
|---|---|---|
| `vendor_known` | Vendor isn't one of our BC vendors | vendor_unknown → vendor_master |
| `vendor_blocked` | Vendor is blocked in BC | other → ap_manager |
| `gstin_present`, `gstin_format` | No vendor GSTIN, or wrong check digit | gst → tax |
| `gstin_status` | GST portal says cancelled / suspended / not found | gst → tax |
| `gstin_vendor` | GSTIN isn't one of the vendor's in BC, or its PAN isn't the vendor's PAN | gst → tax |
| `gstin_name` | Name on the portal differs from the BC vendor (warning only) | — |
| `buyer_gstin` | Buyer GSTIN isn't one of our registrations | gst → tax |
| `tax_type` | Vendor state = place of supply but IGST charged (or the reverse), or CGST ≠ SGST | gst → tax |
| `line_rate` | A line's GST % isn't the rate for its HSN/SAC on the invoice date | gst → tax |
| `totals` | Taxes + taxable ≠ grand total, or lines ≠ taxable | other → ap_manager |
| `irn` | Vendor must e-invoice but there's no IRN (warning only) | — |
| `duplicate` | A similar earlier invoice from the same vendor (score ≥ 60%) | duplicate → ap_manager |
| `bank_account` | Bank account on the invoice isn't the vendor's account in BC | bank_change → vendor_master (critical, payment hold) |

Team, deadline (SLA) and severity come from the **exception_routing** rule table (Rules tab).

**GST rates** are in `pay.hsn_sac_rate`, each with a date range, so an invoice is checked
against the rate on its own date (cartons, HSN 481910: 12% until 21-09-2025, 5% from
22-09-2025). Only our test codes are loaded (migration 0005); a line whose HSN isn't in the
table is "skipped", not failed.

**Duplicate score** (same vendor, earlier invoices only):

| Situation | Score |
|---|---|
| Same number (ignoring punctuation and the l/1, O/0 OCR mix-ups) | 100% |
| Very similar number and same amount | 95% |
| Same amount within 7 days | 80–90% |
| Similar number only | not flagged (vendors number invoices in sequence) |

Exact duplicates (same vendor, number and financial year) are already caught at upload
(status Duplicate) and get a duplicate exception straight away.

## Exceptions tab

- **My queue:** exceptions for your roles (Admin sees all). **All open**, **Closed**.
- Overdue deadlines are shown in red. (Automatic escalation comes later, with MSME in A8.)
- Detail: the invoice, the failed checks, comments, and the actions:

| Exception | Actions | Who |
|---|---|---|
| GST, other, unknown vendor | **Resolved** (fixed: check again), **Waive** (accept as is; reason required; not raised again), **Reject invoice** (reason required) | The team it's routed to, AP manager, Admin |
| Duplicate | Side-by-side comparison; **It's a duplicate** (invoice stopped) or **Not a duplicate** (carries on; the pair isn't flagged again) | AP manager, Admin |
| Bank change | **Verify with bank** (type the account number and IFSC from the invoice; the system checks it's the same account, then the penny drop returns the account holder's name), then **Genuine: lift hold** (needs a successful verification with a matching name, or a phone callback note) or **Fraud: reject invoice** | Verify: vendor master or AP manager. Decide: vendor master only |

To correct data on an invoice with an exception, the AP manager uses **Send back to review**
on the invoice. After it's resubmitted, the checks run again and exceptions whose check now
passes close by themselves ("auto cleared"). **Check again** on the invoice re-runs the checks
(AP manager, tax, vendor master).

## B3: PO, dates, place of supply; reason codes, owners, ageing

### New checks

| Check | Fails when | Exception → team |
|---|---|---|
| `po` | No PO printed and the vendor has no open PO; a printed PO isn't in BC, is another vendor's, or is closed/cancelled | po_problem → purchase |
| `po_date` | Invoice dated before the PO (the order was raised after the invoice) | po_problem → purchase |
| `invoice_date` | Invoice date in the future | invoice_date → ap_manager (Accounts) |
| `invoice_age` | Invoice older than 180 days (warning only) | — |
| `itc_deadline` | Past the last day to claim the GST credit: 30 November after the invoice's financial year (section 16(4)); a warning 30 days before | gst → tax |
| `place_of_supply` | Our GSTIN on the invoice, or the place of supply printed, isn't the state of the PO's location (PUNE → 27) | gst → tax |
| `vendor_known` | (changed) the PAN inside the vendor's GSTIN is on several BC codes: lists them so vendor master chooses | vendor_unknown → vendor_master |

- **Vendors that bill without a PO** (electricity, rent ...): tick **Bills without PO** on the
  Vendors tab (vendor master, AP manager). Kept in our database, the BC sync never changes it.
- **Same PAN on several codes:** the code with a GSTIN in the invoice's state is chosen
  automatically; otherwise the most similar name; otherwise a person chooses.
- **Locations** come from BC (connector 1.3: `locations`, with State Code and GST Registration
  No.). Without them (older connector) the place-of-supply check is skipped.
- Only invoices validated or re-checked from now on get the new checks.

### Reason codes

Closing an exception with **Resolved** or **Waive** needs a **reason** from the
**resolution_reasons** rule table (Rules tab, change it without code). Each reason has a team
(Purchase, Stores, Accounts, Tax, Vendor master), says whether it resolves (check again) or
waives (accept), and some need a note; **Other** always needs one. The decision buttons
(duplicate, bank, variance, workbench) and automatic closures keep their own codes.
Exceptions closed before B3 show "Other (before B3)" with their note.

### Owners and hand-offs

**Pass on** (exception detail): to another team, or to one person in it; the deadline stays.
Every hand-off (and "Take it") is kept with who, when and why, shown as **Who held it**, and a
comment is added.

### Ageing (Exceptions → Ageing)

Open exceptions by age (0–2, 3–7, 8–15, 16–30, over 30 days), by team and by type, overdue
first, with the hours each team held it; **Closed (last 90 days)** also by reason. **Download
CSV** for Excel.

## B4a: vendor types, reverse charge, imports, handwritten bills

The GST checks follow the vendor's **GST Vendor Type** in BC (already sent by the connector;
blank = registered if it has a GSTIN, else unregistered):

| Type | Checks |
|---|---|
| Registered | As before, plus reverse charge |
| Import | No GSTIN or GST expected (`gst_import`); billed in a foreign currency, the **exchange rate** is required at review; goods need the **Bill of Entry** (`bill_of_entry` → tax); imported services are reverse charge (IGST, rate table or 18%) |
| Unregistered | No GST may be charged (`gst_vendor_type` → tax); reverse charge for the services in the table |
| Composition, exempted | GSTIN checked; no GST may be charged |
| SEZ | IGST only (`tax_type`) |

**Reverse charge** (`reverse_charge`): the **reverse_charge_services** rule table (Rules tab)
lists the SAC codes: goods transport by road (GTA, 5%, the transporter may charge GST
instead), legal services, security services, sponsorship (18%). When the vendor charged no GST
on such a line, the GST we pay ourselves is worked out and kept on the invoice
(`reverse_charge`, `rcm_tax_amount`); when it charged GST where it mustn't, an exception for Tax.

**Bill of Entry** (invoice screen, import invoices; AP and Tax): number, date, port, assessable
value, basic customs duty, social welfare surcharge, IGST paid. Saving checks the invoice
again. The IGST paid is the GST credit; the duty is added to the goods' cost at posting (B6).
Imports aren't in GSTR-2B, so the ITC reconciliation leaves them out.

**Handwritten bills**: Azure marks handwritten text; when 30% or more of the text is
handwritten the invoice is flagged: a banner on the review screen, and a person checks every
value before submitting (as for every invoice, but with the warning).

**Foreign currency**: approvals use the amount in rupees (total × exchange rate).

## Fakes (until the real providers)

| Setting | Fake | Answers |
|---|---|---|
| `GSP_PROVIDER=fake` | GST portal | All test GSTINs active, Deccan Traders cancelled (31-10-2026), others "not found". Answers are cached in `gstin_lookup` for `GSTIN_CACHE_HOURS` |
| `BANK_VERIFICATION_PROVIDER=fake` | Penny drop | Vendors' BC accounts → the vendor's name; 99887766554433 / SPTB0000999 → "R K ENTERPRISES"; others → not found |

## What's stored

`validation_run` / `validation_result` (every check of every run), `gstin_lookup`,
`duplicate_candidate` (score, reasons, decision), `bank_change_alert` and `bank_verification`,
`invoice_exception` and `exception_comment`, `audit_log` (`invoice.validated`,
`duplicate.decided`, `bank.verified`, `bank.genuine` / `bank.fraud`, `exception.waived`,
`invoice.rejected`, …).

B4a adds `vendor.gst_vendor_type`, `invoice.is_handwritten`, `invoice.rcm_tax_amount`,
`bill_of_entry`, the `reverse_charge_services` rule table and audit `invoice.bill_of_entry`.
B3 adds `location`, `vendor.no_po_needed`, `exception_assignment` (hand-offs), the
`resolution_reasons` rule table, and audit `exception.reassigned`, `vendor.no_po_needed`.
