# Real BC data in near real time (B0)

Your own BC sandbox (from the A2 setup) feeds a **separate** local database, so the fake test
data and real BC data never mix. Changes in BC arrive within about a minute through webhooks;
the regular sync keeps running as a safety net.

```
BC sandbox ──(change)──► BC sends a notification ──► Cloudflare tunnel ──► listener :8001
     ▲                                                                         │ queues a sync
     └────────────── delta sync reads what changed (connector APIs) ◄── worker ◄┘
```

| What | How often |
|---|---|
| Webhook notification → delta sync | within about a minute of a change (BC groups quick changes) |
| Regular delta sync (safety net) | `BC_SYNC_INTERVAL_MINUTES` (5 recommended with real BC) |
| Full sync (deleted orders, anything missed) | daily (job `bc-sync-full`) |
| Webhook subscriptions renewed / moved to a new tunnel address | every 6 hours (job `bc-webhooks`) |

**Only port 8001 (the listener) goes through the tunnel.** The main API (8000) has no
internet sign-in yet and must never be exposed.

## 1. Update the connector extension in BC (version 1.1)

New in `bc-extension\`:
- APIs `postedPurchaseInvoices` and `openPurchaseInvoices` (vendor ledger: what's paid, for MSME)
- order and receipt lines: `locationCode`, `shortcutDimension1Code`, `shortcutDimension2Code`
- vendor card group **"MSME and e-invoicing (Smart Payables)"**: MSME category, Udyam no.,
  activity, written agreement, e-invoice applicable; the vendor API also returns the payment
  terms in days

Publish it to your sandbox the same way as in A2 (`docs\bc_connector.md`): open `bc-extension`
in VS Code, **Ctrl+F5**. The permission set "SP CONNECTOR READ" is updated by the extension; the
app keeps it.

Then bring the sandbox's test data up to the fake BC's (vendors SP-V004/005, items, orders E-J,
payment terms, MSME details): publish **`bc-test-data`** 1.1 the same way (open the folder in VS
Code, Ctrl+F5), open the page **Smart Payables Test Data**, run **Check prerequisites**, then
**Create test data**. It fills the MSME fields below by itself; by hand it would be, on the vendor cards:

| Vendor | MSME Category | Udyam No. | Activity | Written agreement | Payment terms |
|---|---|---|---|---|---|
| SP-V003 Bright IT | Small | UDYAM-KA-03-0067890 | Services | Yes | 30 days |
| SP-V004 Shree Packaging | Micro | UDYAM-GJ-01-0012345 | Manufacturing | Yes | 30 days |
| SP-V005 Deccan Traders | Micro | UDYAM-MH-26-0011122 | Trading | Yes | 45 days |

## 2. A separate database and settings file

```powershell
scripts\db_create.ps1                      # creates smart_payables_bc (asks the postgres password)
scripts\switch_env.ps1                     # first time: saves your .env as backend\.env.fake
Copy-Item backend\.env.fake backend\.env.bc
notepad backend\.env.bc
```

In `backend\.env.bc` change:

```
DB_NAME=smart_payables_bc
STORAGE_LOCAL_ROOT=storage_bc
BC_MODE=sandbox
BC_TENANT_ID=...            # from A2 (docs\bc_connect_sandbox.md)
BC_ENVIRONMENT=...          # your sandbox name
BC_COMPANY_NAME=...         # the BC company with the test data
BC_CLIENT_ID=...
BC_CLIENT_SECRET=...
BC_SYNC_INTERVAL_MINUTES=5
BC_WEBHOOK_URL=             # step 4
BC_WEBHOOK_SECRET=          # step 4
```

`.env.fake`, `.env.bc` and `storage_bc\` are kept out of Git (`.gitignore`).

```powershell
scripts\switch_env.ps1 bc
scripts\migrate.ps1                        # builds the empty database (0001 ... 0008)
scripts\seed_local.ps1
```

## 3. First full sync and the data-quality report

```powershell
scripts\bc_check.ps1          # each API vs the contract: all OK?
scripts\sync_bc.ps1 -Full
scripts\bc_quality.ps1        # what in the BC data stops invoices from matching
```

The same report is on the **BC sync** tab ("Data quality"). Errors and warnings are fixed in
BC (e.g. a vendor without PAN), then the next sync brings the fix in.

## 4. Webhooks through Cloudflare Tunnel

**a) A secret** (any 16+ random characters), e.g. in PowerShell:

```powershell
-join ((48..57) + (65..90) + (97..122) | Get-Random -Count 32 | ForEach-Object { [char]$_ })
```

Put it in `backend\.env.bc` as `BC_WEBHOOK_SECRET=...`.

**b) The tunnel to port 8001.** Either:

- **Quick tunnel** (no setup; the address changes every time you start it):
  ```powershell
  cloudflared tunnel --url http://localhost:8001
  ```
  It prints `https://<random>.trycloudflare.com`.
- **Named tunnel** (stable address, as in your LQA project): add a hostname, e.g.
  `sp-bc-hooks.<your-domain>`, pointing to `http://localhost:8001`.

Put the https address (no path) in `backend\.env.bc` as `BC_WEBHOOK_URL=https://...`, then
`scripts\switch_env.ps1 bc` again.

**c) Start and register:**

```powershell
scripts\dev.ps1               # also starts the listener (4th window) because BC_WEBHOOK_URL is set
# browser: https://<your tunnel address>/health  ->  {"status":"ok","listener":"bc-webhooks"}
scripts\bc_webhooks.ps1 ensure
scripts\bc_webhooks.ps1       # status: one subscription per API, expiring in 3 days
```

With a quick tunnel, after restarting `cloudflared` you get a new address: update
`BC_WEBHOOK_URL`, restart `scripts\dev.ps1` and run `scripts\bc_webhooks.ps1 ensure` (or wait for
the 6-hourly job): old subscriptions are moved to the new address.

**d) Try it:** in BC, change a vendor's phone number or post a receipt. Within about a minute the
**BC sync** tab shows a new run and "last notification" updates. Without webhooks the change
still arrives with the next regular sync.

To stop webhooks: `scripts\bc_webhooks.ps1 remove` (polling continues).

## 5. Back to the fake data

```powershell
scripts\switch_env.ps1 fake      # then restart scripts\dev.ps1
```

Each database keeps its own data; switching doesn't delete anything.

## What's not in B0

Posting into the real BC (invoices, credit memos, payment holds) comes in B6. With
`BC_MODE=sandbox`, approved invoices wait as "posting failed" exceptions until then.

## Errors

| Message | Meaning |
|---|---|
| `postedPurchaseInvoices: not available from BC yet` | The connector in BC is still 1.0: publish 1.1 (step 1) |
| `BC_WEBHOOK_URL must be a public https:// address` | Use the tunnel's https address |
| `Webhook subscriptions failed ... handshake` | BC couldn't reach the listener: is `run_webhook.ps1` running, the tunnel up, `/health` reachable from a browser? |
| 401 / 403 / 404 from BC | Same as A2: see `docs\bc_connect_sandbox.md` |
