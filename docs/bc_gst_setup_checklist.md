# GST setup checklist (once, in company `SP Template`)

The test-data extension creates vendors, items and orders, but not the GST setup itself.
Do this once in `SP Template`, then copy it to `Smart Payables Test Co` (see
`docs\bc_sandbox_setup.md`). Find each page with BC's search.

All numbers here are **fictional test values**. The GST rates are chosen for testing, not as tax
advice. Never send the test GSTINs to a live GST portal lookup.

The demo company may already contain some of this (states, units of measure). Check before you
create, and keep existing records.

## 1. States

Page **States**. These three must exist, with these codes:

| Code | Description | State Code (GST Reg. No.) |
|---|---|---|
| `GJ` | Gujarat | 24 |
| `MH` | Maharashtra | 27 |
| `KA` | Karnataka | 29 |

If your demo company already uses other codes for these states, either add these three, or
change the three `State...Txt` labels at the top of `bc-test-data\src\SPTestDataMgt.Codeunit.al`
to match.

## 2. Company information

Page **Company Information**:

| Field | Value |
|---|---|
| Name | Smart Payables Test Co |
| State Code | `MH` |
| P.A.N. No. | `AABCS1234K` |
| GST Registration No. | `27AABCS1234K1ZG` |

## 3. GST registration numbers

Page **GST Registration Nos.**: add both of the company's registrations.

| Code | State Code | Description |
|---|---|---|
| `27AABCS1234K1ZG` | `MH` | Pune (main) |
| `29AABCS1234K1ZC` | `KA` | Bengaluru |

## 4. GST groups

Page **GST Group**:

| Code | GST Group Type | Description |
|---|---|---|
| `SP-G18` | Goods | Smart Payables test goods 18% |
| `SP-S18` | Service | Smart Payables test services 18% |

## 5. HSN/SAC codes

Page **HSN/SAC**:

| GST Group Code | Code | Type | Description |
|---|---|---|---|
| `SP-G18` | `7214` | HSN | Bars and rods of iron or non-alloy steel |
| `SP-G18` | `7208` | HSN | Flat-rolled products of iron or non-alloy steel |
| `SP-G18` | `7318` | HSN | Screws, bolts, nuts |
| `SP-S18` | `998313` | SAC | IT consulting and support services |

## 6. GST rates

BC India keeps GST rates in its tax engine. Open **Tax Types**, choose **GST**, then **Tax Rates**
(names can differ slightly between versions). Add 18% rates for both groups, for the
supplier/buyer state combinations the scenarios use:

| GST Group | Supplier state | Buyer state | Expected tax |
|---|---|---|---|
| `SP-G18` | `GJ` (Apex) | `MH` | IGST 18% (inter-state) |
| `SP-G18` | `MH` (Pune Fasteners) | `MH` | CGST 9% + SGST 9% (intra-state) |
| `SP-S18` | `KA` (Bright IT) | `MH` | IGST 18% (inter-state) |

The exact columns on the Tax Rates page vary by version; use the dates `from today` with no end
date. Unsure? Send a screenshot of the page and we'll fill it in together.

## 7. Units of measure

Page **Units of Measure**: `KG`, `PCS` and `HOUR` must exist (add any that are missing).

## 8. Number series

The test codes start with `SP-`, so the vendor and item number series must allow manual numbers:

1. **Purchases & Payables Setup** → note the **Vendor Nos.** series.
2. **Inventory Setup** → note the **Item Nos.** series.
3. **No. Series**: for both, tick **Manual Nos.**

## 9. Check

Copy `SP Template` to `Smart Payables Test Co`, open **Smart Payables Test Data** there, and
run **Check prerequisites**. Every line should start with `OK`.

**If "Create test data" later warns that GST isn't calculated on the orders:** BC India may need
a location with a GST registration for purchases. Tell us; we'll add a test location
(`SP-PUNE`) to the extension and this checklist.
