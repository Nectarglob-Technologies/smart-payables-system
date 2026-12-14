# Approvals, debit notes and posting to BC (A7)

From **Waiting for approval** to **Posted in BC**.

```
Matched (A6) → debit notes created (from "Debit note" decisions) → approval
   → Approved → posted to BC (worker, outbox) → Posted
   debit note: approved by the AP manager → posted as a credit memo after its invoice
```

## Who approves (approval_matrix rule table, Rules tab)

| Situation | Approver |
|---|---|
| Invoice, **strictly clean** match, under Rs 1 lakh | Approved automatically |
| Invoice under Rs 10 lakh | approver (Suresh) |
| Invoice Rs 10 lakh and above | finance_head (Meera) |
| Debit note | ap_manager (Kavita): purchase decided it in matching, so someone else approves |

**Strictly clean** = matched exactly and no exception was ever waived, decided or resolved by
a person (ones that cleared by themselves, like goods arriving, don't count). Deccan Traders
(GST waived) and Pune Fasteners F (price difference) are under Rs 1 lakh but go to Suresh.

**Four eyes:** whoever submitted or changed an invoice (corrections, lines, manual entry, PO
line picks) can't approve it, even as admin; whoever decided a debit note can't approve it.
The rule table version used is stored with each approval.

The worker publishes the new template version of approval_matrix (debit notes → AP manager)
by itself when it starts: version 1 is kept as "retired" for the record.

## Approvals tab

**My approvals** (your roles), **All waiting**, **Decided**. Each step has a 48-hour
deadline (overdue shown in red; automatic escalation comes with A8). The detail shows the
vendor, amounts and net payable, match result, differences and their decisions, exceptions
and how they were closed, validation warnings, debit notes, and opens the invoice with its
PDF. Actions: **Approve** (posts to BC straight away), **Reject** (reason required: the
invoice is stopped, its draft debit notes cancelled), **Send back to AP** (reason required:
back to review; its approval and draft debit notes are cancelled and redone after resubmit).

## Debit notes

Created when an invoice becomes ready for approval, from the differences marked
**Debit note** in matching:

| Difference | Debit note line |
|---|---|
| Price | (billed rate − PO rate) × quantity |
| Quantity | extra quantity × rate |

GST is the same type and rate as the invoice line (CGST + SGST or IGST). Numbered per Indian
financial year: `DN/26-27/0001`. Example F: Rs 500 + CGST 45 + SGST 45 = **Rs 590**; net
payable Rs 14,750 − Rs 590 = **Rs 14,160**.

**Debit notes** tab: list, status (pending approval → approved → posted → sent to vendor),
**PDF** to send to the vendor (asks for a GST credit note), **Mark sent to vendor**.

When nothing at all on an invoice could be matched (e.g. G: everything already invoiced in
BC), a debit note for the full amount is no longer offered: the screen suggests rejecting.

## Posting to BC

Approval writes a posting message (`outbox_message`) in the same transaction; the worker
sends it (`outbox.send`). Its idempotency key means BC never gets the same document twice,
even after a crash or a retry.

| Message | Sent to BC | Saved |
|---|---|---|
| post_purchase_invoice | vendor, invoice no./date, our GSTIN, lines linked to the receipt lines they matched (so BC marks them invoiced), payment hold | BC document no. (`PI-0001`) and posted no. (`PPI-0001`), status Posted |
| create_credit_memo | the debit note, applied to the posted invoice (sent after the invoice is posted) | BC credit memo no. (`PPCM-0001`) |

After posting, our copy of BC's "quantity invoiced" is updated straight away (the next sync
brings the same numbers from BC), so the goods can't be claimed by another invoice.

**Failures** retry after 30 s, 2 min, 10 min; after 4 attempts a **Posting failed** exception
goes to the AP manager (8 hours) with **Retry posting**.

To test with the fake BC:

```powershell
scripts\fake_bc.ps1 fail-next-posting      # next posting fails once (then the retry works)
scripts\fake_bc.ps1 fail-next-posting 4    # all 4 attempts fail: posting-failed exception
```

The fake BC keeps posted documents in `backend\storage\fake_bc_changes.json`. With a real BC
only the BC writer changes (BC's purchase invoice and credit memo APIs, A2-style connector).

## Safety net

A repeating job (`approvals.catch_up`, every 5 minutes, created by the worker itself) adds
anything missing: approvals for invoices waiting without one, debit notes for decisions without
one, postings for approved invoices not yet queued. This is also how invoices that were
already ready for approval before A7 get their approvals: no need to redo anything.

## What's stored

`approval_request` / `approval_step`, `debit_note` / `debit_note_line`, `outbox_message`,
`invoice.erp_document_no` / `erp_posted_document_no` / `posted_at`, `audit_log`
(`approval.requested`, `invoice.approved` / `rejected` / `sent_back`, `invoice.posted`,
`debit_note.created` / `approved` / `posted` / `sent`, `posting.retried`).
