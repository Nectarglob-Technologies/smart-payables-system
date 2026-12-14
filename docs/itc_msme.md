# ITC reconciliation, MSME deadlines, escalation (A8)

## ITC: GSTR-2B against our books (tab "ITC (GSTR-2B)")

Every month the GST portal builds our **GSTR-2B** for each of our GSTINs from what vendors
filed in their GSTR-1. It is generated on the **14th of the next month**. We may claim input
tax credit (ITC) only for invoices that appear in it.

1. **Fetch**: the GSTR-2B of one of our GSTINs for a month is downloaded (fake GST portal for
   now: `app/integrations/gsp/fake.py`, GSTR-2B section). Fetching again replaces it.
   The job `gstr2b.auto` does this daily from the 15th for last month, for every GSTIN that
   doesn't have it yet. The tax team can also press **Fetch GSTR-2B** on the tab at any time.
2. **Reconcile** (`app/services/itc/reconcile.py`): our invoices billed to that GSTIN in that
   month (ready for approval, approved, posting or posted) are paired with the 2B entries by
   vendor GSTIN + invoice number (separators and OCR mix-ups ignored) + financial year.

| Result | Meaning | IMS suggestion |
|---|---|---|
| Matched | Same amounts (Rs 1 tolerance) and date | Accept |
| Date differs | Same amounts, other date | Accept |
| Amount differs | Taxable value or tax differs by more than Rs 1 | Keep pending, ask vendor to amend |
| Other GSTIN | Same number, reported under another GSTIN of the same PAN | Pending |
| Not in 2B | The vendor hasn't filed it: ITC at risk | — |
| Not in our books | In the 2B, but we don't have it (or it's still being processed / rejected) | Pending, reject if never received |
| ITC not available | In the 2B, but the portal says ITC isn't available | Pending |

3. **ITC at risk** on one of our invoices (amount differs, other GSTIN, not in 2B, ITC not
   available) opens an **"ITC at risk" exception** for the tax team (72 hours, high).
   **Nothing is put on payment hold automatically.** Neha decides on the ITC tab:

| Decision | Effect |
|---|---|
| Follow up | Exception waits for the vendor (not escalated) |
| Hold payment | Invoice on payment hold; a posted invoice gets "On Hold" in BC through the outbox. Exception stays open |
| Accept 2B | Claim per the 2B values (reason needed); exception closed |
| Not eligible | ITC not claimed (reason needed); exception closed |
| Linked | It's our invoice / the same vendor (reason needed) |
| Reject in IMS | We'll reject it on the portal's IMS (reason needed) |

4. **Fixed later**: an invoice missing in November's 2B that appears in December's (filed late)
   is matched there; its exception closes by itself and an ITC payment hold is lifted.
   A decision stays with a result as long as the result doesn't change on a refetch.
5. **Vendor credit notes**: a credit note in the 2B (CDNR) for one of our debit notes (same
   vendor, same total) marks the debit note "vendor credit note received".

The invoice screen shows the ITC result; the payment hold can be released by the tax team
("Release hold") or the AP manager. A bank-change hold isn't affected.

Fake 2B data (`docs\test_scenarios.md`): November for 27AABCS1234K1ZG has A, BC, E (lower
taxable value), F, G, H, X-BIG, X-LOW, X-RATE and PF/26-27/1199 (never received by us);
December for 29AABCS1234K1ZC has D (Bright IT filed late); December for 27AABCS1234K1ZG has
Pune Fasteners' credit note PF/CN/26-27/014 for our debit note on F (Rs 590).

## MSME payment deadlines (tab "MSME")

Section 15 of the MSMED Act and section 43B(h) of the Income Tax Act: **micro and small**
enterprises registered on **Udyam** must be paid within **45 days** of accepting the goods if
there's a written agreement, **15 days** if there isn't. **Medium enterprises and traders are
not covered.** A purchase paid late can only be deducted in the year it's actually paid, and
interest is owed to the vendor.

- Vendor details come from BC (category, Udyam no., activity, written agreement, payment terms).
- **Day of acceptance** = the latest goods receipt matched to the invoice; the invoice date if
  there is none (services).
- **Pay by** = acceptance + payment terms, at most 45 days (15 days without an agreement).
  Set when the invoice is ready for approval; checked again every hour (`msme.check`) and
  after every BC sync. BC gets the pay-by date as the invoice's due date when earlier.
- **Due in 7 days or less and unpaid**: an "MSME payment due" exception for the finance head
  (24 hours, high); **overdue = critical**.
- **Payments** come from BC with every sync (posted purchase invoices: remaining amount).
  Paid in full: the exception closes by itself.
- Fake BC: `scripts\fake_bc.ps1 pay SPI/2291` (or with an amount for a part payment), then
  `scripts\sync_bc.ps1`.

Fake vendors: SP-V003 Bright IT (small, services, agreement, 30 days), SP-V004 Shree Packaging
(micro, manufacturing, agreement, 30 days), SP-V005 Deccan Traders (micro but **trader**: not
covered).

## Escalation and "Needs me"

- Job `exceptions.escalate` (every 15 minutes): an open exception past its deadline goes to the
  **AP manager** (level 1); after another full deadline period to the **finance head** (level 2).
  The team it belongs to keeps it; the people it's escalated to can act on it too and see it
  in their "Mine" list. A comment is added each time. Waiting-for-vendor exceptions aren't
  escalated. Exceptions owned by the AP manager go straight to the finance head; the finance
  head's own are not escalated.
- **Approvals** past their 48 hours can also be decided by the finance head (four eyes still apply).
- **Notifications are in the app only**: "Needs me" in the header counts the exceptions and
  approvals waiting for the current user (overdue and escalated ones marked), refreshed every minute.

## Code

| What | Where |
|---|---|
| Reconciliation logic | `backend/app/services/itc/reconcile.py` |
| Fetch, reconcile, decisions | `backend/app/services/itc/service.py`, `sql.py` |
| Payment hold (BC outbox) | `backend/app/services/payment_hold.py` |
| MSME deadlines | `backend/app/services/msme/service.py`, `sql.py` |
| Escalation, attention | `backend/app/services/escalation.py` |
| Endpoints | `backend/app/api/compliance.py` |
| Jobs | `backend/app/jobs/handlers.py` (`exceptions.escalate`, `msme.check`, `gstr2b.auto`) |
| Screens | `frontend/src/ItcPanel.tsx`, `MsmePanel.tsx`, `AttentionBadge.tsx` |
| Database | migration `0007_itc_msme` |
