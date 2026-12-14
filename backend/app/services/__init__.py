"""Business logic, one sub-package per area:

bc_sync/         copy BC master data, POs and receipts into our database (A2)
audit.py         activity log (A3)
invoices/        upload, extraction, review (A4)
validation/      GST, duplicate and bank-change checks (A5)
exceptions/      exception queues, decisions, SLAs (A5, A6)
matching/        invoice / PO / goods receipt matching (A6)
approvals/       approvals, debit notes, posting to BC (A7)
reconciliation/  GSTR-2B / ITC matching, MSME (A8, to come)
"""
