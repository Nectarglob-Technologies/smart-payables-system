"""SQL for validation. Plain strings; :params; CAST(x AS type)."""

GET_INVOICE = """
SELECT * FROM pay.invoice WHERE id = :invoice_id AND company_id = :company_id
"""

# B3: the POs printed on the invoice, with their lines' locations and GST states
PO_FACTS = """
SELECT po.po_no, po.vendor_id, v.erp_no AS vendor_no, po.status, po.order_date,
       COALESCE(array_agg(DISTINCT pl.location_code) FILTER (WHERE pl.location_code IS NOT NULL),
                CAST('{}' AS text[])) AS locations,
       COALESCE(array_agg(DISTINCT CAST(l.gst_state_code AS text))
                    FILTER (WHERE l.gst_state_code IS NOT NULL),
                CAST('{}' AS text[])) AS states
FROM pay.purchase_order po
JOIN pay.vendor v ON v.id = po.vendor_id
LEFT JOIN pay.purchase_order_line pl ON pl.purchase_order_id = po.id
LEFT JOIN pay.location l ON l.company_id = po.company_id AND l.code = pl.location_code
WHERE po.company_id = :company_id AND upper(po.po_no) = ANY(CAST(:po_nos AS text[]))
GROUP BY po.id, v.erp_no
"""

OPEN_PO_COUNT = """
SELECT count(*) FROM pay.purchase_order
WHERE company_id = :company_id AND vendor_id = :vendor_id AND status IN ('open', 'released')
"""

NO_PO_NEEDED = "SELECT no_po_needed FROM pay.vendor WHERE id = :vendor_id"

PAN_CODES = """
SELECT erp_no FROM pay.vendor WHERE company_id = :company_id AND pan = :pan ORDER BY erp_no
"""

GET_LINES = "SELECT * FROM pay.invoice_line WHERE invoice_id = :invoice_id ORDER BY line_no"

GET_VENDOR = """
SELECT v.id, v.erp_no, v.name, v.pan, v.is_blocked, v.e_invoice_applicable, v.gst_vendor_type,
       COALESCE(array_agg(CAST(g.gstin AS text)) FILTER (WHERE g.gstin IS NOT NULL),
                CAST('{}' AS text[])) AS gstins
FROM pay.vendor v LEFT JOIN pay.vendor_gstin g ON g.vendor_id = v.id
WHERE v.id = :vendor_id
GROUP BY v.id
"""

SET_VENDOR = "UPDATE pay.invoice SET vendor_id = :vendor_id WHERE id = :invoice_id"

# B4: the Bill of Entry of an import, and the GST we pay under reverse charge
BILL_OF_ENTRY = "SELECT * FROM pay.bill_of_entry WHERE invoice_id = :invoice_id"

SET_REVERSE_CHARGE = """
UPDATE pay.invoice SET reverse_charge = :reverse_charge, rcm_tax_amount = :rcm_tax
WHERE id = :invoice_id
"""

RATES_FOR = """
SELECT hsn_sac_code, gst_rate, effective_from, effective_to
FROM pay.hsn_sac_rate
WHERE hsn_sac_code = ANY(CAST(:codes AS text[]))
"""

CACHED_GSTIN = """
SELECT * FROM pay.gstin_lookup
WHERE gstin = :gstin AND checked_at > now() - make_interval(hours => :hours)
"""

SAVE_GSTIN = """
INSERT INTO pay.gstin_lookup
    (gstin, legal_name, trade_name, status, taxpayer_type, state_code, registration_date,
     cancellation_date, e_invoice_enabled, raw_response, checked_at)
VALUES (:gstin, :legal_name, :trade_name, :status, :taxpayer_type, :state_code,
        :registration_date, :cancellation_date, :e_invoice_enabled, CAST(:raw AS jsonb), now())
ON CONFLICT (gstin) DO UPDATE SET
    legal_name = EXCLUDED.legal_name, trade_name = EXCLUDED.trade_name, status = EXCLUDED.status,
    taxpayer_type = EXCLUDED.taxpayer_type, state_code = EXCLUDED.state_code,
    registration_date = EXCLUDED.registration_date, cancellation_date = EXCLUDED.cancellation_date,
    e_invoice_enabled = EXCLUDED.e_invoice_enabled, raw_response = EXCLUDED.raw_response,
    checked_at = now()
"""

START_RUN = "INSERT INTO pay.validation_run (invoice_id) VALUES (:invoice_id) RETURNING id"

FINISH_RUN = (
    "UPDATE pay.validation_run SET outcome = :outcome, finished_at = now() WHERE id = :run_id"
)

INSERT_RESULT = """
INSERT INTO pay.validation_result
    (validation_run_id, invoice_id, invoice_line_id, check_code, outcome, severity, message,
     details)
VALUES (:run_id, :invoice_id, :line_id, :check_code, :outcome, :severity, :message,
        CAST(:details AS jsonb))
"""

# Earlier invoices of the same vendor that this one could repeat (not ones already
# decided "not a duplicate" with this invoice).
DUPLICATE_POOL = """
SELECT i.id, i.invoice_no, i.invoice_date, i.grand_total, v.erp_no AS vendor_no,
       (i.vendor_id <> :vendor_id) AS other_code
FROM pay.invoice i
JOIN pay.vendor v ON v.id = i.vendor_id
WHERE i.company_id = :company_id AND i.id <> :invoice_id
  -- A9: the same vendor, or another vendor code with the same PAN (client: several codes
  -- per PAN), so an invoice can't be booked once under each code
  AND (i.vendor_id = :vendor_id OR v.pan = (SELECT pan FROM pay.vendor WHERE id = :vendor_id))
  AND i.document_type = :document_type
  AND i.status NOT IN ('draft', 'rejected', 'duplicate', 'cancelled')
  AND i.created_at < :created_at
  AND NOT EXISTS (
      SELECT 1 FROM pay.duplicate_candidate d
      WHERE d.invoice_id = :invoice_id AND d.candidate_invoice_id = i.id
        AND d.decision = 'not_duplicate')
"""

SAVE_CANDIDATE = """
INSERT INTO pay.duplicate_candidate (invoice_id, candidate_invoice_id, score, reasons)
VALUES (:invoice_id, :candidate_id, :score, CAST(:reasons AS jsonb))
ON CONFLICT (invoice_id, candidate_invoice_id) DO UPDATE
    SET score = EXCLUDED.score, reasons = EXCLUDED.reasons
RETURNING id, decision
"""

ACTIVE_BANK_HASHES = """
SELECT account_hash, account_last4 FROM pay.vendor_bank_account
WHERE vendor_id = :vendor_id AND is_active
"""

FIND_BANK_ALERT = """
SELECT * FROM pay.bank_change_alert
WHERE vendor_id = :vendor_id AND new_account_hash = :hash
ORDER BY created_at DESC LIMIT 1
"""

INSERT_BANK_ALERT = """
INSERT INTO pay.bank_change_alert
    (company_id, vendor_id, invoice_id, previous_account_last4, new_account_hash,
     new_account_last4, new_ifsc, detected_from)
VALUES (:company_id, :vendor_id, :invoice_id, :previous_last4, :hash, :last4, :ifsc, 'invoice')
RETURNING id
"""

SET_PAYMENT_HOLD = """
UPDATE pay.invoice SET payment_hold = :hold, payment_hold_reason = :reason WHERE id = :invoice_id
"""

SET_STATUS_AND_IRN = """
UPDATE pay.invoice SET status = :status, irn_status = :irn_status WHERE id = :invoice_id
"""
