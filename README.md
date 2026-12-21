# Smart Payables System

India AP compliance and control layer for Microsoft Dynamics 365 Business Central:
GST checks, GSTR-2B / ITC protection, duplicate and bank-fraud controls, matching,
debit notes, exceptions and approvals.

**Current stage:** A2b, the BC connector extension (connect to `BC-Project2-Dev` next, see `docs\bc_connector.md`).

## Folders

| Folder | Holds |
|---|---|
| `backend/` | Python API (FastAPI), a self-contained uv project: `pyproject.toml`, `uv.lock`, `.venv`, `.env`, migrations, tests |
| `frontend/` | React web app (Vite + Fluent UI) |
| `bc-extension/` | Smart Payables Connector: the read-only BC APIs the sync reads (installed for customers) |
| `bc-test-data/` | BC extension that creates the test scenarios in the sandbox (never installed for customers) |
| `scripts/` | PowerShell commands for everyday work |
| `sql/` | Database and role creation scripts (the baseline schema) |
| `docs/` | Project notes |

## First-time setup (Windows)

Needs: Git, uv, Node.js LTS, PostgreSQL with the `smart_payables` database already
created by the `sql\` scripts (`scripts\db_setup.ps1` does that on a new machine).

```powershell
cd C:\Projects\smart-payables-system
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned      # once per Windows user
Get-ChildItem -Recurse -Filter *.ps1 | Unblock-File      # once, after extracting a ZIP

scripts\setup.ps1          # uv sync (backend\.venv + uv.lock), backend\.env, npm install
notepad backend\.env       # set DB_APP_PASSWORD and DB_OWNER_PASSWORD
scripts\migrate.ps1        # records the baseline (your schema already exists)
scripts\test.ps1           # fast tests
scripts\test.ps1 -Integration   # + tests against your local database
```

## Everyday commands

| Command | Does |
|---|---|
| `scripts\dev.ps1` | Starts API, worker and web app, each in its own window |
| `scripts\run_api.ps1` | API at http://localhost:8000 (docs at /docs) |
| `scripts\run_worker.ps1` | Background worker: runs queued jobs and the repeating BC sync |
| `scripts\run_web.ps1` | Web app at http://localhost:5173 (start the API first, in another window) |
| `scripts\test.ps1` | Tests (`-Integration` adds the database tests) |
| `scripts\lint.ps1` | ruff + mypy (`-Fix` to auto-fix) |
| `scripts\migrate.ps1` | Apply database migrations (`-Show` for the current version) |
| `scripts\seed_local.ps1` | Test company, BC connection, demo users, default rules, repeating jobs (safe to rerun) |
| `scripts\reset_local.ps1` | Delete all local data, then seed and sync again (local only) |
| `scripts\sync_bc.ps1` | Copy BC data into the database (`-Full` reads everything) |
| `scripts\fake_bc.ps1 receive PO-1004 40` | Fake BC only: pretend goods were received (then `sync_bc.ps1`) |
| `scripts\fake_bc.ps1 fail-next-posting` | Fake BC only: the next posting to BC fails |
| `scripts\make_samples.ps1` | Write the sample invoice PDFs to `samples\invoices\` (to upload on the Invoices tab) |
| `scripts\bc_check.ps1` | Test each BC API against the contract (no database needed) |

Run a single Python command in the backend environment: `cd backend; uv run python ...`.
Add a package: `cd backend; uv add <package>` (updates `pyproject.toml` and `uv.lock`; commit both).

## Business Central sync

`BC_MODE` in `backend\.env` picks the source: `fake` (built-in test scenarios, no BC needed)
or `sandbox` (see `docs\bc_connect_sandbox.md`). The fields read from BC: `docs\bc_api_contract.md`.

```powershell
scripts\migrate.ps1        # once: applies migration 0002
scripts\seed_local.ps1     # once: creates "Smart Payables Test Co" and its BC connection
scripts\sync_bc.ps1        # or "Sync now" on the BC sync tab of the web app
```

## Invoices (intake, extraction, review)

See `docs\invoice_intake.md`. Upload on the Invoices tab, the worker reads each file with
the AI (`AI_PROVIDER=fake` for now), then review, correct and submit.

## Validation and exceptions

See `docs\validation.md`. Submitted invoices are checked automatically (GST, duplicates,
bank change); problems become exceptions on the Exceptions tab for the right team. B3 adds
PO, date, GST-credit-deadline and place-of-supply checks, reason codes for closing, passing an
exception on, and the **Ageing** view (needs BC connector 1.3.0.0 for locations). B4a adds
vendor types from BC (import with Bill of Entry and exchange rate, unregistered, composition,
exempted, SEZ), reverse charge (rule table) and handwritten bills. B4b adds Division /
Location on every invoice line (split per receipt location) and per-vendor learning from
corrections.

## Matching

See `docs\matching.md`. Validated invoices are matched to PO lines and goods receipts;
price and quantity differences go to purchase and stores. `scripts\fake_bc.ps1 receive`
pretends goods arrived in BC. B2 adds unit conversion (MT ↔ KG), charges (freight not on the
PO, a transporter's freight spread over receipts) and the **Resolve the differences**
workbench on the invoice screen (needs BC connector 1.2.0.0 for item units).

## Approvals, debit notes, posting

See `docs\approvals.md`. Ready invoices are approved (automatically, by an approver or the
finance head), debit notes are created from "debit note" decisions, and approved documents
are posted to BC. `scripts\fake_bc.ps1 fail-next-posting` tests posting failures.

People sign in with their Microsoft 365 accounts (`AUTH_MODE=entra`, roles assigned in
Microsoft Entra: `docs\sign_in.md`); locally the "Signed in as" dropdown still works
(`AUTH_MODE=local`).

Invoices can also arrive by email: a shared mailbox is read every 5 minutes and its PDF/image
attachments become invoices (`docs\email_intake.md`; test it with `MAIL_PROVIDER=fake` and
`scripts\fake_mail.ps1`).

The team that has to act gets an email: a new exception goes to the team it's routed to, an
approval to the approver, the decision back to AP (`docs\notifications.md`). While testing,
`NOTIFY_TEST_RECIPIENT` sends everything to one address, marked `[SP TEST → Tax team]` etc.;
the Notifications tab lists every email by team.

With your BC sandbox (B6a), approved invoices become purchase invoices in BC, created for an
accountant to post (`ERP_POST_MODE=create`) or posted straight away (`post`). From B6b debit
notes become credit memos, each line carries its TDS section (rule table `tds_sections`), and
imports go in their currency with the Bill of Entry and a customs-duty invoice. The BC setup
needed and `scripts\bc_posting_check.ps1`: `docs\bc_posting.md`.

## Real BC data (B0)

See `docs\bc_realtime.md`: your BC sandbox feeds a separate database (`scripts\switch_env.ps1
fake|bc`), changes arrive within a minute through webhooks (listener on port 8001 behind a
Cloudflare tunnel), and `scripts\bc_quality.ps1` lists what in the BC data needs fixing.

## Reading real invoices (B1)

With `AI_PROVIDER=azure` the app reads any invoice with Azure Document Intelligence (Layout,
or the invoice model as a second opinion), checks the e-invoice QR signature, finds the vendor
by GSTIN, PAN or name, and caps Azure pages per day. `scripts\ai_pilot.ps1` measures reading
accuracy on your own invoices; `scripts\ai_replay.ps1` re-reads saved answers for free.
See [docs/ai_extraction.md](docs/ai_extraction.md).

## Demo, API and safety net (A9)

[docs/walkthrough.md](docs/walkthrough.md) is a 30-minute click-by-click demo on the fake data;
[docs/api.md](docs/api.md) lists the API endpoint behind every action in the app.
`scripts\test.ps1 -Integration` includes an end-to-end test (upload to payment): run it after
every change.

## ITC, MSME, escalation

See `docs\itc_msme.md`. The GSTR-2B is fetched and reconciled with our invoices (ITC tab);
ITC at risk goes to the tax team, who decide (nothing is held automatically). MSME vendors'
45/15-day payment deadlines are tracked from the goods receipt (MSME tab), with payments from
BC. Overdue exceptions escalate to the AP manager, then the finance head; "Needs me" in the
header shows what's waiting. `scripts\fake_bc.ps1 pay SPI/2291` pretends a payment in BC.

## Platform: users, jobs, activity log, rules

See `docs\platform.md` (the demo users and their roles, how jobs retry, what the activity log
records, how rule tables work) and `docs\test_scenarios.md` (the fake BC test data, scenario
by scenario, and which phase uses each one).

## Rules

- Money is always `Decimal` (`app.core.money`), never `float`.
- The app connects as `pay_app`; migrations as `pay_owner`. Table changes only through Alembic.
- Outside services (storage, AI, later BC/GSP/queue) are used only through their interfaces in
  `app/integrations` and `app/ai`; `backend\.env` picks the local or real version.
- `backend\.env` holds secrets and is never committed. `uv.lock` is always committed.

## Troubleshooting

| Problem | Fix |
|---|---|
| `running scripts is disabled on this system` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| `uv is not installed` | `winget install astral-sh.uv`, then a new PowerShell window |
| `/health/ready` says unreachable | Check `DB_*` in `backend\.env`; is PostgreSQL running? |
| `password authentication failed` in migrate | `DB_OWNER_PASSWORD` in `backend\.env` is wrong |
| Web page says API not reachable | Start `scripts\run_api.ps1` first |
| Jobs stay "queued" | Start `scripts\run_worker.ps1` (restart it after code changes) |
| `Unknown user …` / `isn't set up yet` | Run `scripts\seed_local.ps1` |
| `Needs one of these roles` | Switch user at the top right (e.g. Admin) |
