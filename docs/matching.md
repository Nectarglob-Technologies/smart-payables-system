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

## B2: units, charges and the resolution workbench

### Units of measure

The invoice line is put into the PO's unit before matching: **1.2 MT at Rs 60,000** against a
PO in KG becomes **1,200 KG at Rs 60**, and the screen notes the conversion. The item's own
units come from BC (connector 1.2: `itemUnitsOfMeasure`, e.g. SP-ROD12 MT = 1000 KG,
SP-BOLT10 BOX = 100 PCS); common units also convert without BC within one kind (KG/G/MT/QTL,
PCS/DOZEN, M/CM/MM). Spellings are cleaned ("Kgs.", "Nos", "Ton"). Units that can't be
converted are left as they are, with a note; the quantity/price difference then shows it.

### Charges (freight, packing, loading, insurance, customs)

Lines without an item are recognised as charges from the wording and the SAC code (9965
transport → freight, 9985/9967 → packing/loading ...), saved in `invoice_line.charge_type`.

| Case | What happens |
|---|---|
| The PO has a charge line (freight on PO-1005) | Matched to it like before (by description / price) |
| Not on the PO, small | Within the **charge** row of match_tolerance (**2% of the invoice and at most Rs 1,000**): accepted automatically (`extra_charge`, within tolerance) |
| Not on the PO, larger | `extra_charge` difference → missing_po exception → purchase: **pay it** or **don't pay it** (debit note line "Charge not ordered, not accepted") |
| Another vendor's freight (transporter) | In the workbench, **Spread as a charge**: find the receipt lines (receipt no., delivery challan, PO, vendor or item, any vendor), spread **by value** (default) or **by quantity**; treatment **item charge** (default: adds to the stock cost in BC at posting, B6) or **G/L account**. The line is then left out of matching. |

### A person's receipts

**Choose receipts…** on an item line: the screen shows every receipt line of the vendor's open
POs with received, invoiced in BC, claimed by our other invoices and still open; type the
quantity to take from each (in the PO's unit). The invoice is matched again with
`method = manual`. "Back to automatic" clears the choice. Picks of receipt lines that no
longer belong to the PO line are ignored (automatic again).

### The workbench (invoice screen → "Resolve the differences")

| Difference | Choices |
|---|---|
| Price | Pay the invoice rate · Pay the PO rate (debit note for the difference) |
| Quantity | Pay only what was received (debit note) · Hold the rest until it's received |
| Not received | Hold until it's received |
| Not on PO (item) | Pay it · Don't pay this line (debit note) |
| Extra charge | Pay the charge · Don't pay the charge (debit note) |

- One choice **per line** (A6's exception screen decides all differences of a type at once;
  both still work).
- Who can decide: the team the exception belongs to (purchase for price / not on PO / extra
  charge, stores for quantity / not received), the AP manager, an escalation role, admin.
  Choosing receipts and spreading charges: AP clerk, AP manager, purchase, stores.
- When every difference of an exception is decided, the exception closes (or waits, when
  something is on hold) and the invoice is checked again. All "debit note" choices go on
  **one debit note per invoice**, made when approval starts (A7).
- Totals: billed · debit note · on hold · undecided · **to pay** (before GST).
- Quantity tolerance stays **0%** (the `quantity` row of match_tolerance; change it there).

Tests: `tests\test_matching_b2.py` (no database) and the two `test_workbench_*` tests in
`tests\test_matching_db.py`.

## B4b: Division / Location per invoice line

After every match each invoice line gets where its cost goes in BC: the **location** and the
two global dimensions (**dimension 1 = Division**). In order:

1. a person's choice (workbench → **Location / Division…**; "Back to automatic" undoes it)
2. the receipts it's matched to; at different locations the line is **split** by the amount
   matched at each (e.g. 600 KG at PUNE, 400 KG at BLR)
3. the PO line (services, 2-way)
4. a spread charge: like the receipt lines it's spread over
5. the vendor's default (Vendors tab → vendor → Default Division / Location), for lines
   without a PO

A line left without a location or Division shows a warning on the invoice screen and in the
workbench (BC would refuse to post it in B6). Stored in `invoice_line_dimension`.

## What's stored

`match_run` (each attempt; `is_current` marks the latest; tolerances used),
`match_allocation` (invoice line → PO line → receipt line, quantity, amount, method),
`variance` (expected, actual, amount, %, within tolerance, decision), `invoice_line.manual_po_line_id`
(a person's choice), `audit_log` (`invoice.matched`, `variance.accept` / `variance.debit_note` /
`variance.wait_for_receipt`, `invoice.po_line_picked`).

B2 adds `item_unit_of_measure` (from BC), `invoice_line.charge_type`, `manual_allocation`
(a person's receipt lines and quantities), `charge_assignment` (a charge's share per receipt
line, basis, treatment), `match_run.tolerance_snapshot.notes` (unit conversions) and audit
`match.receipts_chosen` / `match.charge_assigned`.
