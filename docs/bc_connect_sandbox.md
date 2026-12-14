# Switching the sync from the fake BC to your sandbox

Do this once `BC-Project2-Dev` exists with the test data (`docs\bc_sandbox_setup.md`) and the connector
extension (A2b) is published. Two steps need your tenant's **Global Administrator**.

## 1. Register the app in Microsoft Entra

1. Open the **Microsoft Entra admin center** (`https://entra.microsoft.com`) → **App registrations → New registration**.
2. Name: `smart-payables-local`. Supported account types: **this organizational directory only**. Register.
3. On its **Overview** page, note the **Application (client) ID** and **Directory (tenant) ID**.
4. **Certificates & secrets → New client secret** → copy the secret **value** right away (it's shown once).
5. **API permissions → Add a permission → Dynamics 365 Business Central → Application permissions**
   → tick **API.ReadWrite.All** → Add.
6. **Grant admin consent** for your tenant. *(Global Administrator needed.)*

## 2. Allow the app into Business Central

In `BC-Project2-Dev`, search **Microsoft Entra Applications** → **New**:

| Field | Value |
|---|---|
| Client ID | the Application (client) ID from step 1 |
| Description | Smart Payables local backend |
| State | Enabled |

Under **User Permission Sets**, add **D365 READ** (and the connector extension's permission set
once A2b is published) for company **Smart Payables Test Co**. Then choose **Grant Consent**.

## 3. Settings in `backend\.env`

```
SP_COMPANY_NAME=Smart Payables Test Co (sandbox)
BC_MODE=sandbox
BC_TENANT_ID=<Directory (tenant) ID>
BC_ENVIRONMENT=BC-Project2-Dev
BC_COMPANY_NAME=Smart Payables Test Co
BC_CLIENT_ID=<Application (client) ID>
BC_CLIENT_SECRET=<secret value>
BANK_HASH_KEY=<a long random text, set once and never change>
```

Generate a key in PowerShell:
`-join ((48..57)+(65..90)+(97..122) | Get-Random -Count 48 | ForEach-Object {[char]$_})`

`SP_COMPANY_NAME` is **our** company record that the data is copied into. A different name
from the fake one keeps the two data sets apart: both have vendor `SP-V001`, but with different
BC ids, and one company can't hold both. `BC_COMPANY_NAME` stays the company's name in BC.

Then run `scripts\seed_local.ps1` (creates the sandbox company record and its connection) and
`scripts\sync_bc.ps1 -Full`.

## 4. Errors and what they mean

| Message | Check |
|---|---|
| Login to Microsoft Entra failed | Tenant ID, client ID, secret (and that the secret hasn't expired) |
| BC returned 401 | Admin consent (step 1.6) and the Microsoft Entra Applications page (step 2) |
| BC returned 403 | The app's permission sets in BC |
| BC returned 404 | The connector extension isn't published in `BC-Project2-Dev`, or the company name is wrong |
| Company '…' not found | `BC_COMPANY_NAME` must match the company name in BC exactly |

**Switching back to the fake BC:** set `BC_MODE=fake` and `SP_COMPANY_NAME=Smart Payables Test Co`
again. Each company record keeps its own copied data, so you can switch back and forth.
