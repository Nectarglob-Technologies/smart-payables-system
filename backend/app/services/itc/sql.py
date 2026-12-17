"""SQL for GSTR-2B and ITC reconciliation. Plain strings; :params; CAST(x AS type)."""

REGISTRATIONS = """
SELECT id, gstin, state_code, trade_name, is_default
FROM pay.company_gst_registration
WHERE company_id = :company_id AND is_active
ORDER BY is_default DESC, gstin
"""

REGISTRATION = """
SELECT id, gstin FROM pay.company_gst_registration
WHERE id = :registration_id AND company_id = :company_id
"""

UPSERT_RETURN = """
INSERT INTO pay.gstr2b_return
    (company_gst_registration_id, return_period, generated_on, source, status, entry_count)
VALUES (:registration_id, :period, :generated_on, :source, 'reconciling', :entry_count)
ON CONFLICT (company_gst_registration_id, return_period) DO UPDATE
SET generated_on = EXCLUDED.generated_on, source = EXCLUDED.source, status = 'reconciling',
    entry_count = EXCLUDED.entry_count, downloaded_at = now()
RETURNING id
"""

RETURN_STATUS = "UPDATE pay.gstr2b_return SET status = :status WHERE id = :return_id"

# Refetch: results that point at the old entries keep their invoice (history), the ones that
# only had an entry (missing in books) go; then the entries are replaced.
DETACH_OLD_ENTRIES = """
UPDATE pay.itc_reconciliation SET gstr2b_entry_id = NULL
WHERE invoice_id IS NOT NULL
  AND gstr2b_entry_id IN (SELECT id FROM pay.gstr2b_entry WHERE gstr2b_return_id = :return_id)
"""

DELETE_OLD_ENTRY_RESULTS = """
DELETE FROM pay.itc_reconciliation
WHERE invoice_id IS NULL
  AND gstr2b_entry_id IN (SELECT id FROM pay.gstr2b_entry WHERE gstr2b_return_id = :return_id)
"""

DELETE_ENTRIES = "DELETE FROM pay.gstr2b_entry WHERE gstr2b_return_id = :return_id"

INSERT_ENTRY = """
INSERT INTO pay.gstr2b_entry
    (gstr2b_return_id, return_section, supplier_gstin, supplier_name, document_type, document_no,
     document_date, place_of_supply, reverse_charge, taxable_amount, igst_amount, cgst_amount,
     sgst_amount, cess_amount, itc_available, itc_unavailable_reason, supplier_filing_date)
VALUES
    (:return_id, :section, :supplier_gstin, :supplier_name, :document_type, :document_no,
     :document_date, :place_of_supply, :reverse_charge, :taxable, :igst, :cgst,
     :sgst, :cess, :itc_available, :itc_unavailable_reason, :supplier_filing_date)
RETURNING id
"""

# Our side for one GSTIN and month: invoices billed to that GSTIN in the month (unless already
# settled in another month's 2B), plus older ones that were missing from an earlier 2B.
BOOKS = """
SELECT i.id, upper(regexp_replace(i.vendor_gstin, '\\s', '', 'g')) AS vendor_gstin,
       i.invoice_no, i.invoice_date, i.taxable_amount AS taxable,
       (i.igst_amount + i.cgst_amount + i.sgst_amount + i.cess_amount) AS tax
FROM pay.invoice i
WHERE i.company_id = :company_id AND i.buyer_gst_registration_id = :registration_id
  AND i.document_type = 'invoice' AND i.vendor_gstin IS NOT NULL
  AND i.status IN ('pending_approval', 'approved', 'posting', 'in_erp', 'posted')
  AND (
      (i.invoice_date >= :start AND i.invoice_date < :end
       AND NOT EXISTS (SELECT 1 FROM pay.itc_reconciliation r
                       WHERE r.invoice_id = i.id AND r.is_current
                         AND r.return_period <> :period AND r.status <> 'missing_in_2b'))
      OR (i.invoice_date < :start
          AND EXISTS (SELECT 1 FROM pay.itc_reconciliation r
                      WHERE r.invoice_id = i.id AND r.is_current
                        AND (r.status = 'missing_in_2b' OR r.return_period = :period)
                        AND COALESCE(r.decision, '') <> 'not_eligible'))
  )
"""

# Older invoices never reconciled yet (e.g. last month's 2B wasn't fetched): matched if they
# are in this 2B (filed late), otherwise left alone.
BOOKS_UNCHECKED = """
SELECT i.id, upper(regexp_replace(i.vendor_gstin, '\\s', '', 'g')) AS vendor_gstin,
       i.invoice_no, i.invoice_date, i.taxable_amount AS taxable,
       (i.igst_amount + i.cgst_amount + i.sgst_amount + i.cess_amount) AS tax
FROM pay.invoice i
WHERE i.company_id = :company_id AND i.buyer_gst_registration_id = :registration_id
  AND i.document_type = 'invoice' AND i.vendor_gstin IS NOT NULL
  AND i.status IN ('pending_approval', 'approved', 'posting', 'in_erp', 'posted')
  AND i.invoice_date < CAST(:start AS date)
  AND i.invoice_date >= CAST(:start AS date) - interval '18 months'
  AND NOT EXISTS (SELECT 1 FROM pay.itc_reconciliation r WHERE r.invoice_id = i.id AND r.is_current)
"""

# Earlier results (to carry decisions over when nothing changed).
PREVIOUS = """
SELECT r.id, r.invoice_id, r.status, r.decision, r.decision_note, r.decided_by, r.decided_at,
       r.details->>'key' AS key
FROM pay.itc_reconciliation r
WHERE r.company_id = :company_id AND r.is_current
  AND ((r.return_period = :period AND r.details->>'registration_id' = :registration_id)
       OR r.invoice_id = ANY(CAST(:invoice_ids AS uuid[])))
"""

RETIRE = """
UPDATE pay.itc_reconciliation SET is_current = false
WHERE company_id = :company_id AND is_current
  AND ((return_period = :period AND details->>'registration_id' = :registration_id)
       OR invoice_id = ANY(CAST(:invoice_ids AS uuid[])))
"""

INSERT_RESULT = """
INSERT INTO pay.itc_reconciliation
    (company_id, return_period, invoice_id, gstr2b_entry_id, status, tax_difference, details,
     ims_suggestion, decision, decision_note, decided_by, decided_at)
VALUES (:company_id, :period, :invoice_id, :entry_id, :status, :tax_difference,
        CAST(:details AS jsonb), :ims_suggestion, :decision, :decision_note, :decided_by,
        :decided_at)
RETURNING id
"""

SET_ITC_STATUS = """
UPDATE pay.invoice SET itc_status = :itc_status, updated_at = now()
WHERE id = :invoice_id AND itc_status <> 'claimed'
"""

# Which of our invoices a 2B entry could be, in any status (for "missing in books").
OUR_INVOICES_FROM = """
SELECT i.id, i.invoice_no, i.invoice_date, i.status
FROM pay.invoice i
WHERE i.company_id = :company_id
  AND upper(regexp_replace(COALESCE(i.vendor_gstin, ''), '\\s', '', 'g')) = :gstin
ORDER BY i.created_at DESC LIMIT 500
"""

VENDOR_BY_GSTIN = """
SELECT v.id, v.name FROM pay.vendor_gstin g JOIN pay.vendor v ON v.id = g.vendor_id
WHERE v.company_id = :company_id AND g.gstin = :gstin
LIMIT 1
"""

# A vendor credit note in the 2B for one of our debit notes (same vendor, same total).
DEBIT_NOTE_FOR_CREDIT_NOTE = """
SELECT d.id, d.debit_note_no, d.status, d.vendor_credit_note_no
FROM pay.debit_note d
JOIN pay.vendor_gstin g ON g.vendor_id = d.vendor_id AND g.gstin = :gstin
WHERE d.company_id = :company_id
  AND d.status IN ('approved', 'posted', 'sent_to_vendor', 'vendor_credit_note_received')
  AND abs(d.total_amount - :total) <= 1
  AND (d.vendor_credit_note_no IS NULL OR d.vendor_credit_note_no = :document_no)
ORDER BY (d.vendor_credit_note_no = :document_no) DESC NULLS LAST, d.debit_note_date
LIMIT 1
"""

CREDIT_NOTE_RECEIVED = """
UPDATE pay.debit_note
SET status = 'vendor_credit_note_received', vendor_credit_note_no = :document_no,
    vendor_credit_note_date = :document_date, updated_at = now()
WHERE id = :debit_note_id
"""

PERIODS = """
SELECT r.id, r.return_period, r.generated_on, r.source, r.status, r.entry_count, r.downloaded_at,
       g.id AS registration_id, g.gstin
FROM pay.gstr2b_return r
JOIN pay.company_gst_registration g ON g.id = r.company_gst_registration_id
WHERE g.company_id = :company_id
ORDER BY r.return_period DESC, g.gstin
"""

RETURN_FOR = """
SELECT r.* FROM pay.gstr2b_return r
WHERE r.company_gst_registration_id = :registration_id AND r.return_period = :period
"""

LIST = """
SELECT r.id, r.return_period, r.status, r.tax_difference, r.details, r.ims_suggestion,
       r.decision, r.decision_note, r.decided_at, u.display_name AS decided_by_name,
       r.invoice_id, i.invoice_no, i.invoice_date, i.status AS invoice_status, i.itc_status,
       i.payment_hold, i.payment_hold_reason, i.payment_status,
       (i.igst_amount + i.cgst_amount + i.sgst_amount + i.cess_amount) AS our_tax,
       e.id AS entry_id, e.return_section, e.supplier_gstin, e.supplier_name, e.document_type,
       e.document_no, e.document_date, e.taxable_amount AS entry_taxable,
       (e.igst_amount + e.cgst_amount + e.sgst_amount + e.cess_amount) AS entry_tax,
       e.itc_available, e.supplier_filing_date,
       COALESCE(v.name, e.supplier_name, i.vendor_name_printed) AS vendor_name,
       COALESCE(i.vendor_gstin, e.supplier_gstin) AS gstin
FROM pay.itc_reconciliation r
LEFT JOIN pay.invoice i ON i.id = r.invoice_id
LEFT JOIN pay.gstr2b_entry e ON e.id = r.gstr2b_entry_id
LEFT JOIN pay.vendor v ON v.id = i.vendor_id
LEFT JOIN pay.app_user u ON u.id = r.decided_by
WHERE r.company_id = :company_id AND r.is_current
  AND r.return_period = :period AND r.details->>'registration_id' = :registration_id
ORDER BY CASE r.status WHEN 'matched' THEN 9 WHEN 'date_mismatch' THEN 5 ELSE 0 END,
         abs(r.tax_difference) DESC, i.invoice_no, e.document_no
"""

GET = """
SELECT r.*, i.status AS invoice_status, i.invoice_no
FROM pay.itc_reconciliation r LEFT JOIN pay.invoice i ON i.id = r.invoice_id
WHERE r.id = :recon_id AND r.company_id = :company_id
"""

DECIDE = """
UPDATE pay.itc_reconciliation
SET decision = :decision, decision_note = :note, decided_by = :user_id, decided_at = now()
WHERE id = :recon_id AND is_current
RETURNING id
"""

# Invoice screen: the latest result for one invoice.
FOR_INVOICE = """
SELECT r.id, r.return_period, r.status, r.tax_difference, r.details, r.ims_suggestion,
       r.decision, r.decision_note, r.reconciled_at
FROM pay.itc_reconciliation r
WHERE r.invoice_id = :invoice_id AND r.is_current
ORDER BY r.reconciled_at DESC LIMIT 1
"""

OPEN_ITC_EXCEPTION = """
SELECT * FROM pay.invoice_exception
WHERE invoice_id = :invoice_id AND exception_type = 'itc_risk'
  AND status IN ('open', 'in_progress', 'waiting_vendor')
"""

POINT_EXCEPTION = """
UPDATE pay.invoice_exception
SET source_id = :recon_id, summary = :summary, updated_at = now()
WHERE id = :exception_id
"""

ACTIVE_REGISTRATION_PERIODS = """
SELECT g.id FROM pay.company_gst_registration g
WHERE g.company_id = :company_id AND g.is_active
  AND NOT EXISTS (SELECT 1 FROM pay.gstr2b_return r
                  WHERE r.company_gst_registration_id = g.id AND r.return_period = :period)
"""
