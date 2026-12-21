# API: every action in the app (A9)

Every button in the web app calls one of these endpoints, so anything a person does can also
be done by another program: pages or buttons inside Business Central (integration levels 1
and 2), a script, or another ERP. All paths start with `http://localhost:8000/api/v1`. The
full, always-current list with request and response fields is the interactive page
**http://localhost:8000/docs** (generated from the code).

**Who is calling:** with `AUTH_MODE=entra`, a Microsoft access token for *Smart Payables API*
(`Authorization: Bearer …`, see `docs\sign_in.md`); every endpoint except `/health` and
`/auth/config` needs it. With `AUTH_MODE=local` (development), the `X-User-Email` header (the
user switcher; no header = admin), as in the PowerShell examples below.
Roles are checked on every call exactly as in the app. Before go-live this becomes a real
login (Microsoft Entra ID) for people and a service identity for BC: see the deployment phase.

## Invoices

| Action | Method and path |
|---|---|
| Upload files | `POST /invoices/upload` (multipart, up to 20 files) |
| Inbox list | `GET /invoices` |
| Find by vendor code and number | `GET /invoices/lookup?vendor_no=SP-V001&invoice_no=INV/2026/778` (A9; "INV-778" = "INV/778") |
| Everything the review screen shows | `GET /invoices/{id}` |
| The original file | `GET /documents/{document_id}/file` |
| Correct a field / a line value | `POST /invoices/{id}/fields` |
| Add / delete a line | `POST /invoices/{id}/lines`, `DELETE /invoices/{id}/lines/{line_no}` |
| Choose the PO line for an invoice line | `POST /invoices/{id}/lines/{line_no}/po-line` |
| Workbench: lines, receipts, differences and their choices, totals (B2) | `GET /invoices/{id}/workbench` |
| Workbench: decide differences (B2) | `POST /invoices/{id}/workbench/decisions` `{"decisions":[{"variance_id":…,"action":"accept"\|"debit_note"\|"wait_for_receipt"}]}` |
| Choose receipts for a line (B2) | `PUT /invoices/{id}/lines/{line_no}/receipts` `{"picks":[{"receipt_line_id":…,"qty":400}]}` (`[]` = automatic) |
| Spread a charge over receipt lines (B2) | `PUT /invoices/{id}/lines/{line_no}/charge` `{"receipt_line_ids":[…],"basis":"value"\|"quantity","treatment":"item_charge"\|"gl_account"}` (`[]` = remove) |
| Find receipt lines of any vendor (B2) | `GET /receipts/search?q=GRN-501` |
| Submit | `POST /invoices/{id}/submit` |
| Send back to review | `POST /invoices/{id}/send-back` |
| Check again (validation + matching) | `POST /invoices/{id}/recheck` |
| Release a payment hold | `POST /invoices/{id}/release-hold` |
| Not an invoice / read again / enter by hand | `POST /documents/{id}/not-invoice`, `/retry`, `/manual` |

## Exceptions

| Action | Method and path |
|---|---|
| List (mine / my team / all) | `GET /exceptions?scope=…` |
| Detail | `GET /exceptions/{id}` |
| Take it, comment | `POST /exceptions/{id}/take`, `/comments` |
| Resolve, waive (B3: `{"reason_code": "PO_RAISED", "note": …}`; the reasons are in the detail's `reasons`) | `POST /exceptions/{id}/resolve`, `/waive` |
| Pass on to a team or person (B3) | `POST /exceptions/{id}/reassign` `{"role": "stores", "user_id": null, "note": …}` |
| Ageing: open, or closed in the last N days (B3) | `GET /exceptions-ageing?status=open\|closed&days=90`, CSV: `GET /exceptions-ageing.csv?…` |
| Reject the invoice | `POST /exceptions/{id}/reject-invoice` |
| Duplicate: is / isn't | `POST /exceptions/{id}/duplicate-decision` |
| Bank change: verify (penny drop), decide | `POST /exceptions/{id}/bank-verify`, `/bank-decision` |
| Price / quantity variance: accept or debit note | `POST /exceptions/{id}/variance-decision` |
| Posting failed: retry | `POST /exceptions/{id}/retry-posting` |
| What needs me (badge) | `GET /attention` |

## Notifications

| Action | Method and path |
|---|---|
| The emails sent (newest first), by team / status | `GET /notifications?team=tax&status=failed` |
| One email as sent (HTML) | `GET /notifications/{id}/body` |
| Send a test email to a team (AP manager, admin) | `POST /notifications/test` `{"team": "tax"}` |
| Send a failed one again (AP manager, admin) | `POST /notifications/{id}/retry` |

## Approvals and debit notes

| Action | Method and path |
|---|---|
| My approvals / all | `GET /approvals?scope=…`, `GET /approvals/{id}` |
| Approve or reject | `POST /approvals/{id}/decide` |
| Debit notes, PDF, mark as sent | `GET /debit-notes`, `GET /debit-notes/{id}/pdf`, `POST /debit-notes/{id}/sent` |

## ITC and MSME

| Action | Method and path |
|---|---|
| ITC overview, results per GSTIN and month | `GET /itc`, `GET /itc/results?registration_id=…&period=202611` |
| Fetch GSTR-2B | `POST /itc/fetch` |
| Decide on an ITC mismatch | `POST /itc/results/{id}/decision` |
| MSME overview | `GET /msme` |

## BC data

| Action | Method and path |
|---|---|
| Connection and webhook status | `GET /bc/status` |
| Data-quality report | `GET /bc/quality` |
| Sync now (waits) / in the background | `POST /bc/sync?mode=delta\|full`, `POST /bc/sync-job` |
| Sync history | `GET /bc/sync-runs` |
| Is BC ready for posting? (B6a, read only) | `GET /bc/posting-check` |
| Vendors, purchase orders | `GET /vendors`, `GET /purchase-orders` |
| Vendor may bill without a PO (B3) | `PUT /vendors/{erp_no}/no-po` `{"no_po_needed": true}` |
| Division / Location of an invoice line (B4b; all empty = automatic) | `PUT /invoices/{id}/lines/{line_no}/dimensions` `{"location_code", "dimension_1_code", "dimension_2_code"}` |
| Vendor defaults for lines without a PO (B4b) | `PUT /vendors/{erp_no}/defaults` |
| What we learned about a vendor; forget a lesson (B4b) | `GET /vendors/{erp_no}/learning`, `DELETE /vendors/{erp_no}/lessons/{id}` |
| Sign-in settings for the web app (public) | `GET /auth/config` |
| Emails of the invoice mailbox, with each attachment's outcome | `GET /email/messages` |
| Check the mailbox now (AP clerk, AP manager) | `POST /email/poll` |
| TDS per line and expected TDS (B6b) | `GET /invoices/{id}/tds` |
| Change a line's TDS section (B6b; Tax, AP manager) | `PUT /invoices/{id}/lines/{line_no}/tds` `{"section": "1026" \| null, "automatic": false}` |
| Bill of Entry of an import (B4) | `GET`, `PUT /invoices/{id}/bill-of-entry` `{"boe_no", "boe_date", "port_code", "assessable_value", "basic_customs_duty", "social_welfare_surcharge", "igst_paid"}` |

## Platform

| Action | Method and path |
|---|---|
| Who am I, users | `GET /me`, `GET /users` |
| Jobs, schedules | `GET /jobs`, `GET /jobs/schedules` |
| Run a schedule now (admin) | `POST /jobs/schedules/{name}/run`, e.g. `msme-check`, `exceptions-escalate`, `gstr2b-auto`, `bc-webhooks`, `bc-sync-full` (A9) |
| Retry a failed job, test the worker | `POST /jobs/{id}/retry`, `POST /jobs/test` |
| Activity log | `GET /audit` |
| Rules, try a rule | `GET /rules`, `POST /rules/{rule_key}/evaluate` |
| Health | `GET /health`, `GET /health/ready` |

## Example (PowerShell)

```powershell
$h = @{ "X-User-Email" = "kavita@example.com" }
Invoke-RestMethod "http://localhost:8000/api/v1/invoices/lookup?vendor_no=SP-V002&invoice_no=PF/26-27/1150" -Headers $h
Invoke-RestMethod -Method Post "http://localhost:8000/api/v1/jobs/schedules/msme-check/run" -Headers @{ "X-User-Email" = "admin@example.com" }
```
