# Invoices by email (mailbox intake)

Vendors email their invoices to one mailbox, for example `ap-invoices@yourdomain.com`. Every
5 minutes the worker reads the mailbox, takes the allowed attachments and handles each one
exactly like a file uploaded on the Invoices tab: stored, checked for an exact copy, read by
the AI, then reviewed, validated, matched, approved and sent to BC as usual.

## What happens to each email

| In the email | What the system does |
|---|---|
| A PDF, JPG, PNG or TIFF invoice | **Accepted**: becomes a document, then an invoice to review |
| A file already received before (same file) | **Duplicate**: not read again |
| The company logo or signature in the email body | **Ignored** (inline image, or an image under 10 KB) |
| Another file type (Word, Excel, ZIP, a program named `invoice.pdf.exe`) | **Refused**. The type is checked by the file's content, not its name |
| A file larger than 20 MB | **Refused** |
| A password-protected PDF, or a file that can't be downloaded | **Failed** |
| A forwarded email attached inside the email | **Refused**: forward the invoice file itself |

The email is then moved out of the inbox into one of three folders (created the first time):

- **Processed**: at least one **new** invoice file was accepted.
- **Rejected**: nothing new to read: no allowed file in it, or every invoice file was received
  before (the reason names the invoice it already became). No action needed, except perhaps
  telling the vendor.
- **Failed**: a file couldn't be read (password-protected PDF, download error). Someone should
  look: ask the vendor for a new copy.

Each email is handled **once**: its Internet Message-ID is kept, and an email moved back into
the inbox is only moved out again.

**Unknown senders are processed and flagged.** The sender is compared with the vendors' email
addresses in BC (and their company domain, but not gmail.com and the like). On the
**Email intake** tab an unknown sender shows "unknown sender". On the invoice, a warning
banner shows, and the check *email_sender* says the address isn't the vendor's. It doesn't
block anything; it means "look twice". Fake invoices often come from look-alike addresses.

Where to see it: the **Email intake** tab lists every email with its files and what became of
each (with the invoice number), and has **Check mailbox now**. The invoice screen shows
"Received by email from …".

## Settings (`backend\.env`)

```
MAIL_PROVIDER=fake            # none = off, fake = test folder, graph = Microsoft 365
MAIL_MAILBOX=ap-invoices@yourdomain.com
MAIL_TENANT_ID=               # graph only: your Entra tenant (Directory) ID
MAIL_CLIENT_ID=               # graph only: the app registration's Application (client) ID
MAIL_CLIENT_SECRET=           # graph only: never commit, never paste in chat or email
MAIL_ALLOWED_TYPES=pdf,jpg,png,tiff
MAIL_MAX_FILE_MB=20
MAIL_MIN_IMAGE_KB=10
MAIL_BATCH_SIZE=25
```

After changing them, restart the worker (it reads the mailbox) and the API.

## Testing without a real mailbox (MAIL_PROVIDER=fake)

The fake mailbox is a folder: `backend\mailbox\inbox` (new emails as `.eml` files) and
`Processed`, `Rejected`, `Failed` next to it. It's git-ignored.

```powershell
scripts\fake_mail.ps1 BC                          # sample BC (fresh copy) from Pune Fasteners
scripts\fake_mail.ps1 BC F -Logo                  # two invoices + an inline logo
scripts\fake_mail.ps1 D -From someone@gmail.com   # unknown sender
scripts\fake_mail.ps1 -Bad invoice.pdf.exe        # only a file that must be refused
scripts\fake_mail.ps1 -File D:\scans\inv.pdf      # your own file
```

Then click **Check mailbox now** on the Email intake tab (or wait up to 5 minutes). An `.eml`
saved from Outlook (File → Save As) can also be dropped into the inbox folder.

## Real mailbox: one-time setup in Microsoft 365

You need a Microsoft 365 admin who is also an Exchange admin (Organization Management).

### 1. Create the shared mailbox

Microsoft 365 admin center → **Teams & groups** → **Shared mailboxes** → **Add a shared
mailbox**: name *AP Invoices*, email `ap-invoices@yourdomain.com`. A shared mailbox needs no
licence. Tell your vendors to send invoices there.

### 2. Register the app (sign-in with a secret)

Microsoft Entra admin center → **App registrations** → **New registration**:
1. Name *Smart Payables mail*, accounts in this organizational directory only, no redirect URI.
2. Note the **Application (client) ID** → `MAIL_CLIENT_ID`, and the **Directory (tenant) ID**
   → `MAIL_TENANT_ID`.
3. **Certificates & secrets** → **New client secret** (expiry, for example, 12 months). Copy
   its **Value** at once (it's shown only once) into `backend\.env` as `MAIL_CLIENT_SECRET`.
   Put a reminder in your calendar before it expires.
4. **API permissions: don't add Graph Mail.ReadWrite here.** A Graph application permission
   granted in Entra covers every mailbox in the company. The access comes from step 3
   instead, limited to the one mailbox. If the registration lists *Mail.Read* or
   *Mail.ReadWrite* (Application), remove it and revoke its admin consent.

Use a separate app registration from the BC one: the mailbox app can then read mail only,
and the BC app can only use BC.

### 3. Allow the app on the one mailbox only (Exchange RBAC for Applications)

In **Microsoft Entra admin center → Enterprise applications** (not App registrations), open
*Smart Payables mail* and note its **Application ID** and **Object ID**. Then in PowerShell:

```powershell
Install-Module ExchangeOnlineManagement   # once
Connect-ExchangeOnline

New-ServicePrincipal -AppId <Application ID> -ObjectId <Object ID> -DisplayName "Smart Payables mail"
New-ManagementScope -Name "AP invoices mailbox" `
    -RecipientRestrictionFilter "PrimarySmtpAddress -eq 'ap-invoices@yourdomain.com'"
New-ManagementRoleAssignment -App <Application ID> -Role "Application Mail.ReadWrite" `
    -CustomResourceScope "AP invoices mailbox"

# Check: InScope True for the invoice mailbox, nothing for anyone else's
Test-ServicePrincipalAuthorization -Identity <Application ID> -Resource ap-invoices@yourdomain.com
Test-ServicePrincipalAuthorization -Identity <Application ID> -Resource someone.else@yourdomain.com
```

Mail.ReadWrite (not only Read) is needed because the system moves each email to a folder. It
gives no right to send mail. A change can take up to an hour to apply.

### 4. Switch it on

```
MAIL_PROVIDER=graph
MAIL_MAILBOX=ap-invoices@yourdomain.com
```

Restart the worker and the API. Send a test email with an invoice PDF to the mailbox, then
click **Check mailbox now** on the Email intake tab. The email moves to *Processed* and the
invoice appears on the Invoices tab.

Errors show on the Jobs tab (job *email.poll*) with what to check:
- *sign-in failed*: tenant, client ID or secret (expired?).
- *403*: the role assignment of step 3 is missing or not applied yet.
- *404*: MAIL_MAILBOX isn't the mailbox's exact address.

**Production (Azure):** the same app registration, but signing in with the Container App's
managed identity as a federated credential instead of a secret. That's configuration only,
done with the deployment.
