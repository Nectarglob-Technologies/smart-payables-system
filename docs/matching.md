# Matching (A6): invoice ↔ purchase order ↔ goods receipt

When validation passes, the worker runs the `invoice.match` job. Every invoice line is matched
to a PO line and to the goods receipts in BC (3-way match, services included: the work must be
confirmed in BC as a receipt). Clean invoices become **Ready for approval** (status
`pending_approval`, approvals come in A7); differences become exceptions for purchase or
stores.

## How a line is matched

1. **POs:** the PO numbers on the invoice ("PO-1002, PO-1003"); if none, the vendor's open POs.
2. **PO line:** a person's choice if made; else the same BC item; else HSN + a similar
   description; charge lines (freight) by description or price. POs named on the invoice first.
3. **Billable quantity** per receipt line: received in BC − invoiced in BC − claimed by our
   other invoices not yet posted (validating, exception, ready for approval, approved, posting).
   Two invoices can't claim the same goods.
4. **Oldest receipt first** (Apex rod: 600 from GRN-501, then 400 from GRN-502).
5. **Price:** invoice rate vs PO rate after PO discount. Cheaper than the PO is fine.
6. **Tolerance** (match_tolerance rule table): price within **2% and Rs 5,000** (both must
   hold); quantity 0. Within tolerance: recorded and accepted automatically (the invoice is
   ready for approval, but it isn't a "clean" match, so an approver will be needed in A7).

## Results

| Match result | Meaning | Exception → team |
|---|---|---|
| matched | Everything matches | — (Ready for approval) |
| within_tolerance | Small differences, accepted | — (Ready for approval) |
| variance | Price or quantity over tolerance | price_variance → purchase; quantity_variance → stores |
| unmatched | Nothing could be matched | missing_receipt → stores; missing_po → purchase |

| Difference | Example | Decisions |
|---|---|---|
| Price | F: Rs 12.50 vs Rs 12.00 = +4.17%, Rs 500 | **Accept as billed** (update the PO in BC) · **Debit note** (Rs 500 + 18% GST = Rs 590, created in A7) · Reject invoice |
| Quantity | G: all 500 nuts already invoiced in BC | **Debit note** for the extra quantity · **Wait for receipt** · Reject invoice |
| Not received | D: nothing received on PO-1004 | **Wait for receipt**: matched again automatically after the BC sync that brings the receipt |
| Not on PO | A line no PO has | **Accept** the charge · pick the right PO line · Reject invoice |

Decisions are remembered: when the invoice is matched again, a difference already accepted or
covered by a debit note doesn't raise a new exception. Problems that disappear (e.g. the goods
arrived) close by themselves ("auto cleared").

## On the screens

- **Invoice → Matching:** each invoice line with its PO line, receipt, quantity, PO rate and
  how it was matched (auto / suggested / manual); the differences; and **Pick the PO line**
  per invoice line (AP clerk, AP manager, purchase) when the automatic pairing is wrong.
- **Exceptions:** price/quantity exceptions show the differences, the debit note amount with
  GST, and the decision buttons.
- **Purchase orders:** "Claimed by invoices" per PO line.
- **Invoices list:** "Matching…", "Ready for approval".

## Fake BC: receiving goods (to test "wait for receipt")

```powershell
scripts\fake_bc.ps1 receive PO-1004 40     # stores received 40 hours on PO-1004 line 10000
scripts\sync_bc.ps1                        # the receipt comes in; waiting invoices are re-matched
```

Saved in `backend\storage\fake_bc_changes.json`; `reset_local` deletes it. Every BC sync
(button, background or script) re-queues the invoices waiting for goods.

## What's stored

`match_run` (each attempt; `is_current` marks the latest; tolerances used),
`match_allocation` (invoice line → PO line → receipt line, quantity, amount, method),
`variance` (expected, actual, amount, %, within tolerance, decision), `invoice_line.manual_po_line_id`
(a person's choice), `audit_log` (`invoice.matched`, `variance.accept` / `variance.debit_note` /
`variance.wait_for_receipt`, `invoice.po_line_picked`).
