# Business Central sandbox setup (A2a)

Goal: a BC online sandbox with India localization, a clean template company, and a test
company filled with the Smart Payables scenarios. Do the steps in order.

BC menus and page names change between releases. If something here doesn't match your screen,
use BC's search (the magnifying glass, "Tell me what you want to do") with the page name.

## 1. A work account (Microsoft 365 tenant)

The BC trial only accepts a **work or school email** on a Microsoft 365 / Entra tenant
(not Gmail or Outlook.com).

- Use a **dedicated tenant for this project**, not your company's everyday one: test users,
  app registrations and permissions then stay separate from your real business.
- No tenant yet: create a Microsoft 365 business account first (a basic plan is enough),
  with India as the country.

## 2. Start the Business Central trial

1. Open the Dynamics 365 Business Central product page and choose **Try for free**.
2. Sign in with the work account from step 1. India must be the tenant's country, so the trial
   gets the India localization (environment country **IN**).
3. Wait for the trial to load. This is your **production** trial environment.

**Keep the production trial environment clean.** Use it only for Phase 0 (testing BC's own
Payables Agent and matching) and for demos. All development happens in the sandbox below.

**Trial clock:**
- The trial lasts 30 days and can be extended **once** for another 30 days (BC shows a
  notification with an "Extend trial" link near the end).
- An unused trial is deleted after 45 days. Sign in at least weekly.
- Before day ~50, decide how to continue: buy a BC licence, or join the Microsoft partner
  programme (see the roadmap). Plan this early: a deleted trial takes its sandboxes with it.

## 3. Create the development sandbox

1. Open the **Business Central admin center**: in BC, choose the settings (gear) icon,
   then **Admin center**, or go to `https://businesscentral.dynamics.com/<your tenant>/admin`.
2. **Environments → New**.
3. Fill in:
   | Field | Value |
   |---|---|
   | Name | `BC-Project2-Dev` |
   | Type | Sandbox |
   | Country/region | India (IN) |
   | Version | the latest offered |
4. Wait until its state is **Active**, then open it.

`BC-Project2-Dev` is the name in `bc-test-data\.vscode\launch.json`. If you choose another name,
change it there too.

## 4. Template and test companies

Inside `BC-Project2-Dev`, open the **Companies** page:

1. Select the demo company (CRONUS India) and use **Copy** to make **`SP Template`**.
2. Open `SP Template` and work through `docs\bc_gst_setup_checklist.md` (one time).
3. Back on Companies, copy `SP Template` to **`Smart Payables Test Co`**.

Why two companies: BC never deletes posted documents (receipts, invoices). To reset the test
data, delete `Smart Payables Test Co`, copy `SP Template` again, and rerun "Create test data".
`SP Template` is never changed after the checklist.

## 5. VS Code for AL

1. In VS Code, install the extension **AL Language extension for Microsoft Dynamics 365 Business Central**.
2. **File → Open Folder…** → `C:\Projects\smart-payables-system\bc-test-data`.
3. `Ctrl+Shift+P` → **AL: Download symbols**. Sign in with your work account when asked.
   A `.alpackages` folder appears (not committed to Git).
   - Sign-in fails, or it can't find the environment: add your tenant to
     `.vscode\launch.json`, e.g. `"tenant": "yourcompany.onmicrosoft.com"`, and try again.
4. Press **F5**. VS Code compiles the extension, publishes it to `BC-Project2-Dev` and opens the page
   **Smart Payables Test Data** in the browser.
   - Compile errors: copy the full text from VS Code's **Problems** panel and send it to the
     Smart Payables team. (The extension was written without access to your sandbox.)

## 6. Create the test data

1. In BC, switch to company **`Smart Payables Test Co`** (settings icon → **My Settings** → Company).
2. Search for **Smart Payables Test Data** and open it.
3. **Check prerequisites.** Every line should start with `OK`. Fix each `!!` line using the
   checklist, then check again.
4. **Create test data** and confirm.
5. Copy the result text and keep it: it lists the BC order numbers for each scenario. Any `!!`
   warning: send the full text to the team.

The page refuses to run in a production environment, so it can never create test data in a
real company.

## 7. Check the result in BC

| Open | You should see |
|---|---|
| Vendors | `SP-V001` Apex Steel Supplies, `SP-V002` Pune Fasteners, `SP-V003` Bright IT Services, each with a GST registration number |
| Items | `SP-ROD12`, `SP-PLATE5`, `SP-BOLT10`, `SP-ITSUP`, each with an HSN/SAC code |
| Purchase Orders | 4 orders whose **Vendor Order No.** starts with `SP-TEST-` |
| Posted Purchase Receipts | 4 receipts: `DC-501`, `DC-502`, `DC-611`, `DC-612` |

Details of every record and what it tests: `docs\bc_test_data.md`.
