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
