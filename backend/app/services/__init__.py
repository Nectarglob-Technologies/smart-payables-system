"""Business logic, one sub-package per area as the phases add them:

intake/          invoice intake + extraction (A3)
gst/             GSTIN, tax type, HSN rate, IRN checks (A4)
duplicates/      fuzzy duplicate + bank-change checks (A4)
matching/        PO / receipt / invoice matching (A5)
exceptions/      exception queue and SLAs (A5)
debit_notes/     debit note calculation (A5)
approvals/       approval workflow (A6)
reconciliation/  GSTR-2B matching (A7)
"""
