# Platform (A3): users, background jobs, activity log, rules

The shared building blocks every later phase uses. Everything runs locally; nothing here
needs Azure or Business Central.

## Users and roles

Locally there is no password. The web app has a **"Signed in as"** switcher (top right); the
browser sends the chosen user in the `X-User-Email` header. This only works with
`APP_ENV=local`. Stage B replaces it with Microsoft Entra sign-in; the endpoints don't change.

`scripts\seed_local.ps1` creates the demo team (all `@example.com`):

| User | Role | Does |
|---|---|---|
| Admin | admin | Everything (always passes role checks) |
| Priya | ap_clerk | Uploads invoices, fixes extraction (A4) |
| Kavita | ap_manager | Owns the AP queue, duplicates, failed postings, BC sync |
| Rahul | vendor_master | Bank-change and unknown-vendor exceptions |
| Anita | purchase | Price variances, missing POs, debit note approval |
| Ravi | stores | Quantity variances, missing receipts |
| Neha | tax | GST and ITC exceptions |
| Suresh | approver | Approves invoices ₹1 lakh – ₹10 lakh |
| Meera | finance_head, approver | Approves ₹10 lakh and above, MSME escalations |

In code: `user: UserDep` for "anyone signed in",
`Depends(require_roles("ap_manager"))` for a role check (admin always passes).

## Background jobs

Slow work (BC sync now; AI extraction in A4; GST portal checks in A5) runs in the **worker**,
a separate program: `scripts\run_worker.ps1`. The queue is a table (`pay.job`), so there is no
extra software to install.

- **Enqueue** (web app or code): `queue.enqueue(session, "bc.sync", {"mode": "delta"}, ...)`.
- **Run**: the worker takes the next job (`FOR UPDATE SKIP LOCKED`, so two workers never take
  the same job), runs its handler from `app\jobs\handlers.py`, stores the result.
- **Retry**: a failed attempt waits 30 s, 2 min, 10 min… and runs again, up to
  `max_attempts` (default 3). After that it's **failed**, an activity entry `job.failed` is
  written, and admin sees a **Retry** button on the Jobs tab.
- **No doubles**: a `dedupe_key` (e.g. `bc.sync`) stops the same job being queued twice.
- **Crash-safe**: a job left "running" by a worker that died is picked up again after 15 min.
- **Repeating jobs** (`pay.job_schedule`): the BC sync runs every `BC_SYNC_INTERVAL_MINUTES`
  (default 15; 0 = off). Change it in `backend\.env`, then rerun `scripts\seed_local.ps1`.

New job type in a later phase = one function in `handlers.py` with `@handler("invoice.extract")`.

Try it: Jobs tab → **Run test job** (succeeds) and **Run failing test job** (fails twice,
then shows Retry).

## Activity log (audit)

Every important action writes one row to `pay.audit_log`: who (person, background job or
system), what (`bc.sync`, `job.retried`, later `invoice.approved`…), on which record, and the
before/after values. The database itself makes it **append-only**: the app's database user
can't change or delete rows. The entry is written in the same transaction as the action, so the
log never shows something that was rolled back. Each web request has an id (`X-Request-ID`)
stored with its entries.

In code: `audit.record(session, audit.actor_for(user), "invoice.approved", "invoice", invoice.id, before=..., after=...)`.

Visible on the **Activity** tab to AP manager, finance head and admin.

## Rules (decision tables)

Business rules are tables, not code, so they can change without a release. Format: GoRules
JDM (`backend\rule_templates\*.json`, editable in the free GoRules editor). Evaluated by the
GoRules ZEN engine if installed (`uv sync --extra zen`, done by `scripts\setup.ps1`), otherwise
by a small built-in evaluator that gives the same answers.

| Rule | Decides | Used in |
|---|---|---|
| approval_matrix | Who approves: auto (clean match < ₹1 lakh), approver (< ₹10 lakh), finance head (≥ ₹10 lakh); debit notes → purchase | A7 |
| exception_routing | Which team gets an exception, its SLA hours and severity | A6 |
| match_tolerance | Allowed variance: price 2% / max ₹5,000; quantity and tax rate 0 | A6 |

`seed_local` stores them in `pay.rule_set` as the system default (version 1). A company's own
published version wins over the default. Rules tab: see each table and **Try it** with your own
inputs, e.g. approval_matrix with subjectType `invoice`, cleanMatch `true`, amount `127440`
→ `approver`.

## Starting everything

```powershell
scripts\migrate.ps1        # applies 0003 (job tables)
scripts\seed_local.ps1     # demo users, rules, repeating BC sync
scripts\dev.ps1            # API + worker + web app in three windows
```

Start again from empty: `scripts\reset_local.ps1` (stop the worker first).
