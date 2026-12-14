"""SQL for invoice intake, extraction and review. Plain strings; :params; CAST(x AS type)."""

# ------------------------------------------------------------------ documents

INSERT_DOCUMENT = """
INSERT INTO pay.document
    (tenant_id, company_id, source_channel, sender_email, original_filename, content_type,
     blob_path, sha256, size_bytes)
VALUES (:tenant_id, :company_id, 'upload', :sender_email, :original_filename, :content_type,
        :blob_path, :sha256, :size_bytes)
ON CONFLICT (tenant_id, sha256) DO NOTHING
RETURNING id
"""

FIND_DOCUMENT_BY_SHA = """
SELECT d.id, d.original_filename, d.received_at, i.id AS invoice_id, i.invoice_no
FROM pay.document d
LEFT JOIN LATERAL (
    SELECT id, invoice_no FROM pay.invoice WHERE document_id = d.id ORDER BY created_at DESC LIMIT 1
) i ON true
WHERE d.tenant_id = :tenant_id AND d.sha256 = :sha256
"""

GET_DOCUMENT = """
SELECT id, tenant_id, company_id, original_filename, content_type, blob_path, status,
       document_type, page_count
FROM pay.document
WHERE id = :document_id AND company_id = :company_id
"""

SET_DOCUMENT_STATE = """
UPDATE pay.document
SET status = :status, document_type = COALESCE(CAST(:document_type AS text), document_type),
    page_count = COALESCE(CAST(:page_count AS smallint), page_count)
WHERE id = :document_id
"""

START_EXTRACTION = """
INSERT INTO pay.extraction_run (document_id, provider)
VALUES (:document_id, :provider)
RETURNING id
"""

FINISH_EXTRACTION = """
UPDATE pay.extraction_run
SET status = :status, model_id = :model_id, pages_processed = :pages, error = :error,
    finished_at = now()
WHERE id = :run_id
"""

FAIL_RUNNING_EXTRACTIONS = """
UPDATE pay.extraction_run
SET status = 'failed', error = :error, finished_at = now()
WHERE document_id = :document_id AND status = 'running'
"""

# ------------------------------------------------------------------ lookups

FIND_VENDOR_BY_GSTIN = """
SELECT v.id
FROM pay.vendor_gstin g JOIN pay.vendor v ON v.id = g.vendor_id
WHERE v.company_id = :company_id AND g.gstin = :gstin
ORDER BY g.is_primary DESC
LIMIT 1
"""

# Name match for when the GSTIN is missing or misread; similarity() is from pg_trgm.
FIND_VENDOR_BY_NAME = """
SELECT id, similarity(lower(name), lower(:name)) AS score
FROM pay.vendor
WHERE company_id = :company_id AND similarity(lower(name), lower(:name)) >= 0.45
ORDER BY score DESC
LIMIT 1
"""

FIND_VENDOR_BY_NO = "SELECT id FROM pay.vendor WHERE company_id = :company_id AND erp_no = :erp_no"

FIND_BUYER_REGISTRATION = """
SELECT id FROM pay.company_gst_registration
WHERE company_id = :company_id AND gstin = :gstin AND is_active
"""

FIND_ITEM = """
SELECT id FROM pay.item
WHERE company_id = :company_id
  AND (erp_no = :code OR (CAST(:code AS text) IS NULL AND lower(description) = lower(:description)))
ORDER BY (erp_no = :code) DESC NULLS LAST
LIMIT 1
"""

VALID_STATE = "SELECT code FROM pay.gst_state WHERE code = :code"

# An active invoice with the same vendor + number + financial year (the unique index rule).
FIND_SAME_INVOICE = """
SELECT id, invoice_no, status
FROM pay.invoice
WHERE company_id = :company_id AND vendor_id = :vendor_id AND document_type = :document_type
  AND invoice_no_normalized = pay.normalize_doc_no(:invoice_no)
  AND fiscal_year = pay.indian_fiscal_year(CAST(:invoice_date AS date))
  AND status NOT IN ('rejected', 'duplicate', 'cancelled')
  AND id <> COALESCE(CAST(:exclude_id AS uuid), '00000000-0000-0000-0000-000000000000')
LIMIT 1
"""

# ------------------------------------------------------------------ saving an extraction

INSERT_INVOICE = """
INSERT INTO pay.invoice
    (company_id, document_id, vendor_id, buyer_gst_registration_id, document_type,
     vendor_name_printed, vendor_gstin, buyer_gstin, invoice_no, invoice_date, due_date,
     po_reference, place_of_supply_state, supply_type, taxable_amount, cgst_amount, sgst_amount,
     igst_amount, cess_amount, round_off, grand_total, irn, bank_account_hash, bank_account_last4,
     bank_ifsc, extraction_confidence, status, created_by)
VALUES
    (:company_id, :document_id, :vendor_id, :buyer_gst_registration_id, :document_type,
     :vendor_name_printed, :vendor_gstin, :buyer_gstin, :invoice_no, :invoice_date, :due_date,
     :po_reference, :place_of_supply_state, :supply_type, :taxable_amount, :cgst_amount,
     :sgst_amount, :igst_amount, :cess_amount, :round_off, :grand_total, :irn,
     :bank_account_hash, :bank_account_last4, :bank_ifsc, :extraction_confidence, :status,
     :created_by)
RETURNING id
"""

INSERT_LINE = """
INSERT INTO pay.invoice_line
    (invoice_id, line_no, description, item_code_printed, item_id, hsn_sac_code, qty, uom,
     unit_price, taxable_amount, gst_rate, cgst_amount, sgst_amount, igst_amount, cess_amount,
     line_total)
VALUES
    (:invoice_id, :line_no, :description, :item_code_printed, :item_id, :hsn_sac_code, :qty, :uom,
     :unit_price, :taxable_amount, :gst_rate, :cgst_amount, :sgst_amount, :igst_amount,
     :cess_amount, :line_total)
RETURNING id
"""

INSERT_FIELD = """
INSERT INTO pay.extracted_field
    (invoice_id, invoice_line_id, extraction_run_id, field_name, raw_value, normalized_value,
     confidence, page_no, bounding_box)
VALUES
    (:invoice_id, :invoice_line_id, :extraction_run_id, :field_name, :raw_value,
     :normalized_value, :confidence, :page_no, CAST(:bounding_box AS jsonb))
"""

SAVE_EXACT_DUPLICATE = """
INSERT INTO pay.duplicate_candidate (invoice_id, candidate_invoice_id, score, reasons)
VALUES (:invoice_id, :candidate_id, 1, CAST(:reasons AS jsonb))
ON CONFLICT (invoice_id, candidate_invoice_id) DO NOTHING
"""

# ------------------------------------------------------------------ reading

LIST_INBOX = """
SELECT d.id AS document_id, d.original_filename, d.received_at, d.status AS document_status,
       d.document_type, i.id AS invoice_id, i.status AS invoice_status, i.invoice_no,
       i.invoice_date, i.grand_total, i.extraction_confidence,
       COALESCE(v.name, i.vendor_name_printed) AS vendor_name, v.erp_no AS vendor_no,
       r.error AS last_error, i.payment_hold, vr.outcome AS validation_outcome,
       (SELECT count(*) FROM pay.invoice_exception e
        WHERE e.invoice_id = i.id AND e.status IN ('open', 'in_progress', 'waiting_vendor'))
           AS open_exceptions
FROM pay.document d
LEFT JOIN LATERAL (
    SELECT * FROM pay.invoice WHERE document_id = d.id ORDER BY created_at DESC LIMIT 1
) i ON true
LEFT JOIN pay.vendor v ON v.id = i.vendor_id
LEFT JOIN LATERAL (
    SELECT error FROM pay.extraction_run WHERE document_id = d.id
    ORDER BY started_at DESC LIMIT 1
) r ON true
LEFT JOIN LATERAL (
    SELECT outcome FROM pay.validation_run WHERE invoice_id = i.id
    ORDER BY started_at DESC LIMIT 1
) vr ON true
WHERE d.company_id = :company_id
ORDER BY d.received_at DESC
LIMIT :limit
"""

GET_INVOICE = """
SELECT i.*, v.erp_no AS vendor_no, v.name AS vendor_name, d.original_filename,
       d.content_type, d.status AS document_status, g.gstin AS buyer_registration_gstin
FROM pay.invoice i
LEFT JOIN pay.vendor v ON v.id = i.vendor_id
LEFT JOIN pay.document d ON d.id = i.document_id
LEFT JOIN pay.company_gst_registration g ON g.id = i.buyer_gst_registration_id
WHERE i.id = :invoice_id AND i.company_id = :company_id
"""

GET_LINES = """
SELECT l.*, it.erp_no AS item_no
FROM pay.invoice_line l LEFT JOIN pay.item it ON it.id = l.item_id
WHERE l.invoice_id = :invoice_id
ORDER BY l.line_no
"""

GET_FIELDS = """
SELECT f.field_name, l.line_no, f.raw_value, f.normalized_value, f.confidence, f.page_no,
       f.bounding_box, f.corrected_value, f.corrected_at, u.display_name AS corrected_by_name
FROM pay.extracted_field f
LEFT JOIN pay.invoice_line l ON l.id = f.invoice_line_id
LEFT JOIN pay.app_user u ON u.id = f.corrected_by
WHERE f.invoice_id = :invoice_id
"""

GET_LINE_ID = (
    "SELECT id FROM pay.invoice_line WHERE invoice_id = :invoice_id AND line_no = :line_no"
)

# ------------------------------------------------------------------ review

MARK_FIELD_CORRECTED = """
UPDATE pay.extracted_field
SET corrected_value = :value, corrected_by = :user_id, corrected_at = now()
WHERE invoice_id = :invoice_id AND field_name = :field_name
  AND invoice_line_id IS NOT DISTINCT FROM CAST(:line_id AS uuid)
RETURNING id
"""

# A field the extractor didn't find at all, typed in by a person.
INSERT_CORRECTED_FIELD = """
INSERT INTO pay.extracted_field
    (invoice_id, invoice_line_id, field_name, confidence, corrected_value, corrected_by,
     corrected_at)
VALUES (:invoice_id, :line_id, :field_name, 0, :value, :user_id, now())
"""

SET_INVOICE_STATUS = """
UPDATE pay.invoice SET status = :to_status
WHERE id = :invoice_id AND company_id = :company_id AND status = ANY(CAST(:from_statuses AS text[]))
RETURNING id
"""

NEXT_LINE_NO = (
    "SELECT COALESCE(max(line_no), 0) + 1 FROM pay.invoice_line WHERE invoice_id = :invoice_id"
)

ADD_EMPTY_LINE = """
INSERT INTO pay.invoice_line (invoice_id, line_no, description, taxable_amount, line_total)
VALUES (:invoice_id, :line_no, '', 0, 0)
"""

DELETE_LINE = """
DELETE FROM pay.invoice_line WHERE invoice_id = :invoice_id AND line_no = :line_no RETURNING id
"""

RECALC_LINE_TOTAL = """
UPDATE pay.invoice_line
SET line_total = taxable_amount + cgst_amount + sgst_amount + igst_amount + cess_amount
WHERE invoice_id = :invoice_id AND line_no = :line_no
"""

INVOICE_FOR_DOCUMENT = """
SELECT id, status FROM pay.invoice WHERE document_id = :document_id
ORDER BY created_at DESC LIMIT 1
"""
