"""SQL for MSME payment deadlines. Plain strings; :params; CAST(x AS type)."""

# The vendor's MSME details and the day the goods were accepted (latest receipt matched to
# the invoice).
FACTS = """
SELECT i.id, i.invoice_date, i.status, i.payment_status, i.msme_pay_by_date,
       v.msme_category, v.msme_activity, v.msme_written_agreement, v.payment_terms_days,
       v.udyam_no,
       (SELECT max(gr.receipt_date)
        FROM pay.match_allocation a
        JOIN pay.match_run m ON m.id = a.match_run_id AND m.is_current
        JOIN pay.goods_receipt_line grl ON grl.id = a.goods_receipt_line_id
        JOIN pay.goods_receipt gr ON gr.id = grl.goods_receipt_id
        WHERE m.invoice_id = i.id) AS accepted_on
FROM pay.invoice i
LEFT JOIN pay.vendor v ON v.id = i.vendor_id
WHERE i.id = :invoice_id AND i.company_id = :company_id
"""

SET_PAY_BY = """
UPDATE pay.invoice SET msme_pay_by_date = :pay_by, updated_at = now()
WHERE id = :invoice_id AND msme_pay_by_date IS DISTINCT FROM :pay_by
RETURNING id
"""

# Invoices whose deadline is worked out again (vendor details may have changed in BC).
OPEN_INVOICES = """
SELECT i.id FROM pay.invoice i
JOIN pay.vendor v ON v.id = i.vendor_id
WHERE i.company_id = :company_id AND i.document_type = 'invoice'
  AND i.status IN ('pending_approval', 'approved', 'posting', 'in_erp', 'posted')
  AND i.payment_status <> 'paid'
  AND (v.msme_category IN ('micro', 'small') OR i.msme_pay_by_date IS NOT NULL)
"""

LIST = """
SELECT i.id AS invoice_id, i.invoice_no, i.invoice_date, i.grand_total, i.amount_paid,
       (i.grand_total - i.amount_paid) AS outstanding, i.status, i.payment_status,
       i.last_paid_at, i.msme_pay_by_date, i.payment_hold, i.payment_hold_reason,
       i.erp_posted_document_no,
       v.name AS vendor_name, v.erp_no AS vendor_no, v.msme_category, v.msme_activity,
       v.udyam_no, v.msme_written_agreement, v.payment_terms_days,
       (i.msme_pay_by_date - CAST(:today AS date)) AS days_left
FROM pay.invoice i
JOIN pay.vendor v ON v.id = i.vendor_id
WHERE i.company_id = :company_id AND i.msme_pay_by_date IS NOT NULL
  AND i.status IN ('pending_approval', 'approved', 'posting', 'in_erp', 'posted')
  AND (CAST(:include_paid AS boolean) OR i.payment_status <> 'paid')
ORDER BY i.payment_status = 'paid', i.msme_pay_by_date, i.invoice_no
"""

VENDORS = """
SELECT v.id, v.erp_no, v.name, v.msme_category, v.msme_activity, v.udyam_no,
       v.msme_written_agreement, v.payment_terms_days
FROM pay.vendor v
WHERE v.company_id = :company_id AND v.msme_category <> 'none'
ORDER BY v.name
"""

OPEN_MSME_EXCEPTION = """
SELECT * FROM pay.invoice_exception
WHERE invoice_id = :invoice_id AND exception_type = 'msme_due'
  AND status IN ('open', 'in_progress', 'waiting_vendor')
"""

UPDATE_EXCEPTION = """
UPDATE pay.invoice_exception
SET summary = :summary, severity = :severity, updated_at = now()
WHERE id = :exception_id AND (summary <> :summary OR severity <> :severity)
"""

# Paid (or no longer an MSME invoice): its open deadline exception closes.
SETTLED_WITH_OPEN_EXCEPTION = """
SELECT e.id, e.invoice_id, i.payment_status
FROM pay.invoice_exception e
JOIN pay.invoice i ON i.id = e.invoice_id
WHERE e.company_id = :company_id AND e.exception_type = 'msme_due'
  AND e.status IN ('open', 'in_progress', 'waiting_vendor')
  AND (i.payment_status = 'paid' OR i.msme_pay_by_date IS NULL
       OR i.status IN ('rejected', 'cancelled', 'duplicate'))
"""
