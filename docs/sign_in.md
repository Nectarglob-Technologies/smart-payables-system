# Sign-in with Microsoft Entra ID

People sign in to Smart Payables with their Microsoft 365 account. What each person may do
comes from the role(s) an administrator assigns them in Entra. Everything after sign-in
(checks, approvals, exceptions, BC) works exactly as before.

| `AUTH_MODE` (backend\.env) | Who you are |
|---|---|
| `entra` | Your Microsoft account. The browser sends a token signed by Microsoft; the backend checks it |
| `local` | The "Signed in as" demo-user dropdown. Development and automated tests only; refused unless `APP_ENV=local` |

## How it works

1. You open Smart Payables. The web app asks the backend for the sign-in settings
   (`GET /api/v1/auth/config`).
2. Not signed in → Microsoft's sign-in page (instant, without a password, if you're already
   signed in to Microsoft 365 in this browser; MFA if your company uses it).
3. Back in Smart Payables, the web app asks Microsoft for an **access token** for
   *Smart Payables API*, and sends it with every call (`Authorization: Bearer …`).
4. The backend checks the token: signed by Microsoft, for our API, from our tenant, not
   expired, given to a signed-in person. At your first sign-in your Smart Payables user is
   created; your name, email and roles follow Entra at every sign-in.
5. You stay signed in: the token is renewed quietly in the background. **Sign out** (top right)
   signs you out of Smart Payables and Microsoft in this browser.

Someone with **no role** can sign in, but sees "has no role in Smart Payables: ask your
administrator". If *Assignment required* is switched on (step 9), Microsoft doesn't let
unassigned people in at all.

## Setup in the Microsoft Entra admin center (once)

You need an account that may create app registrations and assign users (Global Administrator
or Application Administrator). Everything is at entra.microsoft.com.

### Part 1: the backend, "Smart Payables API"

**1. Register it.** Identity → Applications → **App registrations → New registration**.
Name `Smart Payables API`, *Accounts in this organizational directory only (Single tenant)*,
no redirect URI → **Register**. Note:
- **Application (client) ID** → `ENTRA_API_CLIENT_ID`
- **Directory (tenant) ID** → `ENTRA_TENANT_ID`

**2. Expose an API.** Left menu **Expose an API** → *Application ID URI* **Add** → keep
`api://<API client ID>` → **Save** (→ `ENTRA_API_URI`). Then **Add a scope**:
scope name `access_as_user`, who can consent *Admins and users*, display name
`Use Smart Payables`, description `Lets the Smart Payables website call its backend as the
signed-in user`, state *Enabled* → **Add scope**.

**3. App roles.** Left menu **App roles → Create app role**, once per row. Allowed member
types *Users/Groups*; the **Value** exactly as below; tick *enable* → **Apply**.

| Display name | Value | Description |
|---|---|---|
| Administrator | `admin` | Everything, including rules and settings |
| AP clerk | `ap_clerk` | Uploads, reviews and submits invoices |
| AP manager | `ap_manager` | Duplicates, debit notes, posting failures |
| Vendor master | `vendor_master` | Vendors and bank account changes |
| Purchase | `purchase` | Price and PO problems |
| Stores | `stores` | Quantity and receipt problems |
| Tax | `tax` | GST and TDS |
| Approver | `approver` | Approves invoices |
| Finance head | `finance_head` | Large approvals |
| Viewer | `viewer` | Read only |

**4. Token version (recommended).** Left menu **Manifest** → `requestedAccessTokenVersion`
(older view: `accessTokenAcceptedVersion`) from `null` to `2` → **Save**. (The backend
accepts both versions.)

### Part 2: the website, "Smart Payables web"

**5. Register it.** **App registrations → New registration**: name `Smart Payables web`,
*Single tenant*, redirect URI platform **Single-page application (SPA)** with
`http://localhost:5173` → **Register**. Note the **Application (client) ID** →
`ENTRA_WEB_CLIENT_ID`. (Later, add the Azure web address under **Authentication** too.)

**6. Let it call the backend.** Left menu **API permissions → Add a permission → APIs my
organization uses → Smart Payables API → Delegated permissions → access_as_user → Add
permissions**, then **Grant admin consent for …** → Yes (status *Granted*). Keep
*Microsoft Graph User.Read*.

No client secret is needed for either registration.

### Part 3: users and roles

**7. Test users** (only if you don't use real colleagues): **Users → New user → Create new
user**, e.g. `sp-priya@nectarglob.com` "Priya (AP clerk)", auto-generated password (copy it).
No Microsoft 365 licence needed to sign in.

| User | Role(s) |
|---|---|
| sp-admin | Administrator |
| sp-priya | AP clerk |
| sp-kavita | AP manager |
| sp-rahul | Vendor master |
| sp-anita | Purchase |
| sp-ravi | Stores |
| sp-neha | Tax |
| sp-suresh | Approver |
| sp-meera | Finance head + Approver |
| your own account | Administrator |

**8. Assign the roles.** **Enterprise applications** (filter *Application type: All
applications*) → **Smart Payables API → Users and groups → Add user/group** → pick the user →
pick the role → **Assign**. One line per user and role. (Assigning groups needs Entra ID P1.)

**9. Only assigned people.** Same enterprise application → **Properties → Assignment
required? → Yes → Save**.

**10. First sign-in of the test users.** In a private window, sign in once as each at
myaccount.microsoft.com, to set their own password (and MFA if required).

## Switching it on (backend\.env)

The values are not secrets (they're visible in the browser anyway). Put them in
`backend\.env.fake` and/or `backend\.env.bc`, then `scripts\switch_env.ps1 fake` (or `bc`):

```
AUTH_MODE=entra
ENTRA_TENANT_ID=<Directory (tenant) ID>
ENTRA_API_CLIENT_ID=<Smart Payables API: Application (client) ID>
ENTRA_API_URI=api://<Smart Payables API: Application (client) ID>
ENTRA_WEB_CLIENT_ID=<Smart Payables web: Application (client) ID>
```

Restart the API and the web app. The web app needs nothing in its own settings: it reads the
values from the backend. Back to the dropdown: `AUTH_MODE=local`.

## Problems

| You see | Meaning |
|---|---|
| "Sign-in is switched on … but not set up" | A value is missing in backend\.env, or the API wasn't restarted |
| Microsoft: AADSTS50011 (redirect URI) | Step 5: the SPA redirect URI must be exactly `http://localhost:5173` |
| Microsoft: AADSTS65001 / consent | Step 6: grant admin consent |
| Microsoft: AADSTS50105 (not assigned) | Step 8: the user has no role assignment (with *Assignment required* on) |
| "… has no role in Smart Payables" | Step 8; then sign out and in again |
| "The token isn't for Smart Payables" | `ENTRA_API_URI` / `ENTRA_API_CLIENT_ID` don't match the API registration |
| "The token is from another organisation" | `ENTRA_TENANT_ID` is wrong, or someone from another company |

A new or removed role applies at the next sign-in, or within about an hour (when the token is
renewed). Sign out and in to see it at once.
