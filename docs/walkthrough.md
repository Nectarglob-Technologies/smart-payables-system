# Walkthrough: the whole system in about 30 minutes (A9)

A click-by-click demo on the **fake** data. Use it to show the system to the client, or to
check after an upgrade that everything still behaves the same. What each sample tests is in
[test_scenarios.md](test_scenarios.md); the automated version of this walkthrough is
`backend\tests\test_end_to_end_db.py`.

## 0. Prepare (5 minutes)

```powershell
scripts\switch_env.ps1 fake          # AI_PROVIDER=fake in .env.fake for a repeatable demo
scripts\migrate.ps1
scripts\sync_bc.ps1 -Full            # every step "succeeded"
scripts\make_samples.ps1             # samples\invoices\*.pdf
scripts\dev.ps1                      # API, worker, web
```

Open http://localhost:5173. Use the **Signed in as** list (top right) to switch person.

A demo on a clean database: back up first (`pg_dump`), then `scripts\reset_local.ps1` and the
steps above. Never on a database with work you want to keep.

## 1. Master data from BC (2 minutes) - as Kavita (AP manager)

| Where | Show | Expect |
|---|---|---|
| **Vendors** | SP-V001 … SP-V005 | GSTIN, PAN, bank (last 4 digits), MSME category |
| **Purchase orders** | PO-1001 | 2 lines, received 600 + 400 rod, 40 plates |
| **BC sync** | runs, data quality | last run succeeded; quality report |

## 2. Reading an invoice (4 minutes) - as Priya (AP clerk)

1. **Invoices** → drop `A_Apex_INV-2026-778.pdf` → **Refresh** → status *Needs review*.
2. **Review**: invoice image left, fields right. Green = sure, amber = check, red = missing.
   Hover a field: what was read, confidence, where it came from.
3. Drop `X_PuneFasteners_scan_blurry.pdf`: amber/red fields, date missing. Type the date
   from the image: the field turns blue ("checked by a person").
4. Drop `X_ShreePackaging_quotation.pdf`: *Not an invoice*.
5. Drop `X_Apex_INV-2026-778_resent.pdf`: *Duplicate* at once (same vendor, number, year).

## 3. Submit and validation (4 minutes)

1. Open INV/2026/778 → **Submit**. Within seconds: *Validating*, then on to matching.
2. Upload and submit `X_Apex_INV-2026-812_new_bank.pdf`: **Exceptions** shows a critical
   *bank change* for Rahul (vendor master), invoice on payment hold.
3. Upload and submit `X_PuneFasteners_PF-1175_wrong_rate.pdf`: *GST rate 12% charged, HSN
   7318 is 18%* for Neha (tax).
4. Upload and submit `I_DeccanTraders_DT-118.pdf`: *GSTIN cancelled* for Neha.

## 4. Matching (4 minutes)

| Sample | Show | Expect |
|---|---|---|
| INV/2026/778 (A) | invoice → **Matching** | rod from GRN-501 + GRN-502, plates from GRN-501: matched |
| `BC_PuneFasteners_PF-1150.pdf` | one invoice, two POs | 500 to PO-1002, 300 to PO-1003 |
| `F_PuneFasteners_PF-1163.pdf` | rate 12.50 vs PO 12.00 | price variance for Anita (purchase): **Debit note** |
| `D_BrightIT_BIT-0412.pdf` | service, nothing received | *missing receipt* for Ravi (stores); then `scripts\fake_bc.ps1 receive PO-1004 40`, `scripts\sync_bc.ps1`: matched |

## 5. Approvals and posting (4 minutes)

| Invoice | Who approves | Show |
|---|---|---|
| PF/26-27/1150 (BC, Rs 11,328) | automatic (clean, under Rs 1 lakh) | *Posted* with a BC number |
| INV/2026/778 (A, Rs 1,27,440) | **Suresh** | as Priya the Approve button is missing; as Suresh: **Approvals** → Approve → *Posted* |
| `X_Apex_INV-2026-830_large.pdf` (Rs 10,97,400) | **Meera** (finance head) | Suresh can't; Meera approves |
| F's debit note DN/26-27/0001 | Kavita | **Debit notes**: PDF, credit memo posted after F |

Four eyes: whoever corrected an invoice can't approve it.

## 6. After posting: ITC, MSME, escalation (5 minutes)

1. **ITC (GSTR-2B)** as Neha → **Fetch** November 2026: A, BC, F, H matched; E amount
   differs; I not in 2B (ITC at risk).
2. **MSME** as Meera: H (Shree Packaging, micro) with its pay-by date.
   `scripts\fake_bc.ps1 pay SPI/2291`, `scripts\sync_bc.ps1`: *Paid*, exception closed.
3. **Needs me** badge (top): open items for the person signed in, escalated ones first.
4. **Activity**: every action, by whom and when.

## 7. Rules and jobs (2 minutes) - as Admin

1. **Rules**: match tolerance, approval matrix, exception routing. Change a value in the
   **Try it** box to show how a decision table answers.
2. **Jobs**: the background jobs and the schedules (BC sync, MSME check, escalation, GSTR-2B);
   **Run now** through the API: `POST /api/v1/jobs/schedules/msme-check/run`.

## 8. Real invoices (optional, 3 minutes)

In `backend\.env.bc` with `AI_PROVIDER=azure` (see [ai_extraction.md](ai_extraction.md)):
upload a real invoice, show the hover texts (read from the page / e-invoice QR / worked out)
and the vendor badge ("vendor found by GSTIN").

## Checklist after an upgrade

- [ ] `scripts\test.ps1` and `scripts\test.ps1 -Integration` pass
- [ ] steps 2-6 behave as in the tables above
- [ ] `scripts\switch_env.ps1 bc`, `scripts\bc_check.ps1`, `scripts\sync_bc.ps1` still work
