# Email notifications

Smart Payables emails the team that has to act. One email per event and team.

| Event (`NOTIFY_EVENTS`) | When | Goes to |
|---|---|---|
| `exception.opened` | A problem is found on an invoice | The team the exception is routed to (Rules tab, *exception_routing*): Tax, Purchase, Stores, Vendor master, AP manager… |
| `exception.reassigned` | Someone passes an exception to another team | That team |
| `exception.escalated` | An exception is past its deadline | AP manager, later the finance head |
| `approval.requested` | An invoice or debit note waits for approval | The approver role from the approval matrix (Approvers or Finance head) |
| `approval.decided` | Approved, rejected or sent back | The AP team (`ap_clerk`) |
| `invoice.needs_review` | A new invoice was read and waits for AP review | The AP team (`ap_clerk`) |

Clean invoices that are approved automatically send no "waiting for approval" email.

**Who is in a team:** everyone active with that role in Smart Payables (the App Roles in
Microsoft Entra, `docs\sign_in.md`), at the email address of their Microsoft account. A person
appears after they've signed in once. Instead of each person you can give a team mailbox:

```
NOTIFY_TEAM_ADDRESSES=tax=tax-team@yourdomain.com;stores=stores@yourdomain.com
```

(Several addresses for one team: `tax=a@x.com|b@x.com`.)

## Testing: every email to one address

```
NOTIFY_TEST_RECIPIENT=you@yourdomain.com
```

Every email then goes to that one address instead of the team, and says clearly which team
it was meant for:

- the subject starts with **`[SP TEST → Tax team]`** (in production: `[Smart Payables]`);
- a yellow box at the top: *TEST NOTIFICATION, meant for: Tax team*, the team's members, and
  the addresses it would go to in production;
- headers `X-SP-Team` (e.g. *Tax team*), `X-SP-Role` (*tax*), `X-SP-Event`
  (*exception.opened*) and `X-SP-Test: yes`.

**Outlook folders per team:** Home → Rules → Manage rules → New rule → *Subject includes*
`[SP TEST → Tax team]` → *Move to folder* "SP – Tax". One rule per team.

The **Notifications** tab lists every email: when, for which team (each team has its own
colour), event, subject, *meant for → sent to*, status. Filter by team or status; click a
subject to see the email exactly as sent. AP managers and admins can **Send a test email** to
any team, and **Send again** a failed one.

Remove `NOTIFY_TEST_RECIPIENT` (leave it empty) to go live. Nothing else changes.

## 1. Try it without Microsoft 365 (fake)

In `backend\.env` (or your `.env.<name>.ps1`):

```
NOTIFY_PROVIDER=fake
NOTIFY_TEST_RECIPIENT=you@yourdomain.com
APP_BASE_URL=http://localhost:5173
```

Restart the worker and the API. The emails are saved as `.eml` files in
`backend\mailbox\Sent` (double-click: they open in Outlook).

## 2. Send through Microsoft 365 (graph)

It uses the same app registration as email intake (`MAIL_TENANT_ID`, `MAIL_CLIENT_ID`,
`MAIL_CLIENT_SECRET`) and sends from `NOTIFY_SENDER`, or from `MAIL_MAILBOX` when that is
empty. The app needs one more Exchange role on that mailbox, **Application Mail.Send**, with
the same scope as in `docs\email_intake.md`, step 3:

```powershell
Connect-ExchangeOnline
New-ManagementRoleAssignment -App <Application ID> -Role "Application Mail.Send" `
    -CustomResourceScope "AP invoices mailbox"

# Check: Application Mail.Send InScope True for the sender mailbox
Test-ServicePrincipalAuthorization -Identity <Application ID> -Resource ap-invoices-dev@yourdomain.com
```

The app can then send only **as that mailbox**, nobody else. Nothing is added in Entra (no
Graph *Mail.Send* permission). A change can take up to an hour to apply.

If you'd rather send from a separate *no-reply* mailbox: create it as a shared mailbox, put it
in the scope too (`-RecipientRestrictionFilter "PrimarySmtpAddress -eq 'ap-invoices@…' -or
PrimarySmtpAddress -eq 'sp-noreply@…'"` with `Set-ManagementScope`), and set
`NOTIFY_SENDER=sp-noreply@yourdomain.com`.

```
NOTIFY_PROVIDER=graph
NOTIFY_SENDER=
NOTIFY_TEST_RECIPIENT=you@yourdomain.com
APP_BASE_URL=http://localhost:5173
```

Restart the worker and the API, then Notifications tab → pick a team → **Send a test email**.
A copy is kept in the sender mailbox's *Sent Items*.

Errors show on the row (and on the Jobs tab, job *notify.send*):
- *403 … Application Mail.Send*: the role assignment is missing or not applied yet.
- *404*: `NOTIFY_SENDER` / `MAIL_MAILBOX` isn't a real mailbox address.
- *sign-in failed*: tenant, client ID or secret (expired?).

A failed send is tried again by the worker (every 2 minutes, 3 times in all), then marked
*failed*.

## How it works

The email is written into `pay.notification` in the same database transaction as the event
(so nothing is emailed for something that was undone), and the worker's job `notify.send`
sends it within seconds. A notification can never stop the work itself: if it can't be
written, the event goes on and the error is logged.

The *Open in Smart Payables* button links to `APP_BASE_URL/?invoice=<id>`, which opens that
invoice (after the Microsoft sign-in if needed). In production set `APP_BASE_URL` to the web
app's address.

**Production (Azure):** the same, with the client secret in Key Vault (or a managed identity /
certificate) as for email intake, and `NOTIFY_TEST_RECIPIENT` empty.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `NOTIFY_PROVIDER` | `none` | `none` = off (the Notifications tab still shows what would be sent, as *skipped*), `fake` = .eml files, `graph` = Microsoft 365 |
| `NOTIFY_SENDER` | empty = `MAIL_MAILBOX` | The mailbox they're sent from |
| `NOTIFY_TEST_RECIPIENT` | empty | Testing: everything goes here, marked with the team |
| `NOTIFY_TEAM_ADDRESSES` | empty | Team mailboxes instead of each person: `role=address;…` |
| `NOTIFY_EVENTS` | all six | Comma-separated list of the events to send |
| `APP_BASE_URL` | `http://localhost:5173` | For the links in the emails |
