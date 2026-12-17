"""SQL for approvals, debit notes and posting. Plain strings; :params; CAST(x AS type)."""

# ------------------------------------------------------------------ approvals

ACTIVE_REQUEST = """
SELECT id, status FROM pay.approval_request
WHERE subject_type = :subject_type AND subject_id = :subject_id
  AND status IN ('pending', 'approved')
ORDER BY requested_at DESC LIMIT 1
"""

INSERT_REQUEST = """
INSERT INTO pay.approval_request (company_id, subject_type, subject_id, rule_set_id, amount)
VALUES (:company_id, :subject_type, :subject_id, :rule_set_id, :amount)
RETURNING id
"""

INSERT_STEP = """
INSERT INTO pay.approval_step
    (approval_request_id, step_no, approver_role, decision, comment, due_at, decided_at, channel)
VALUES (:request_id, 1, :role, :decision, :comment,
        now() + make_interval(hours => :hours),
        CASE WHEN :decision = 'pending' THEN NULL ELSE now() END, NULL)
"""

GET_REQUEST = """
SELECT * FROM pay.approval_request WHERE id = :request_id AND company_id = :company_id
"""

PENDING_STEP = """
SELECT * FROM pay.approval_step
WHERE approval_request_id = :request_id AND decision = 'pending'
ORDER BY step_no LIMIT 1
"""

STEPS = """
SELECT s.step_no, s.approver_role, s.decision, s.comment, s.due_at, s.decided_at, s.channel,
       u.display_name AS acted_by_name
FROM pay.approval_step s LEFT JOIN pay.app_user u ON u.id = s.acted_by_user_id
WHERE s.approval_request_id = :request_id
ORDER BY s.step_no, s.created_at
"""

DECIDE_STEP = """
UPDATE pay.approval_step
SET decision = :decision, acted_by_user_id = :user_id, comment = :comment, decided_at = now(),
    channel = 'web'
WHERE id = :step_id AND decision = 'pending'
RETURNING id
"""

COMPLETE_REQUEST = """
UPDATE pay.approval_request SET status = :status, completed_at = now()
WHERE id = :request_id AND status = 'pending'
RETURNING id
"""

CANCEL_REQUESTS_FOR = """
UPDATE pay.approval_request SET status = 'cancelled', completed_at = now()
WHERE subject_type = :subject_type AND subject_id = :subject_id AND status = 'pending'
"""

LIST = """
SELECT r.id, r.subject_type, r.subject_id, r.amount, r.status, r.requested_at, r.completed_at,
       s.approver_role, s.due_at, s.decision AS step_decision, u.display_name AS acted_by_name,
       COALESCE(i.invoice_no, di.invoice_no) AS invoice_no,
       COALESCE(v.name, dv.name, i.vendor_name_printed) AS vendor_name,
       d.debit_note_no
FROM pay.approval_request r
JOIN LATERAL (
    SELECT * FROM pay.approval_step WHERE approval_request_id = r.id
    ORDER BY (decision = 'pending') DESC, step_no DESC LIMIT 1
) s ON true
LEFT JOIN pay.app_user u ON u.id = s.acted_by_user_id
LEFT JOIN pay.invoice i ON r.subject_type = 'invoice' AND i.id = r.subject_id
LEFT JOIN pay.vendor v ON v.id = i.vendor_id
LEFT JOIN pay.debit_note d ON r.subject_type = 'debit_note' AND d.id = r.subject_id
LEFT JOIN pay.invoice di ON di.id = d.invoice_id
LEFT JOIN pay.vendor dv ON dv.id = d.vendor_id
WHERE r.company_id = :company_id
  AND (CAST(:pending AS boolean) IS NULL OR (r.status = 'pending') = CAST(:pending AS boolean))
  AND (CAST(:roles AS text[]) IS NULL OR s.approver_role = ANY(CAST(:roles AS text[]))
       OR ('finance_head' = ANY(CAST(:roles AS text[])) AND s.decision = 'pending'
           AND s.due_at < now()))
ORDER BY r.status <> 'pending', s.due_at NULLS LAST, r.requested_at DESC
LIMIT :limit
"""

# People who submitted or changed the invoice: they can't approve it (four eyes).
TOUCHED_BY = """
SELECT DISTINCT actor_user_id FROM pay.audit_log
WHERE entity_id = :entity_id AND actor_user_id IS NOT NULL
  AND action IN ('invoice.submitted', 'invoice.field_corrected', 'invoice.manual_entry',
                 'invoice.line_added', 'invoice.line_deleted', 'invoice.po_line_picked')
"""

# Strictly clean: matched exactly, and no exception was ever waived, decided or resolved by a
# person (only ones that cleared by themselves).
NOT_CLEAN_REASONS = """
SELECT
    (SELECT status FROM pay.match_run WHERE invoice_id = :invoice_id AND is_current)
        AS match_status,
    (SELECT count(*) FROM pay.invoice_exception
     WHERE invoice_id = :invoice_id
       AND COALESCE(resolution_code, '') NOT IN ('auto_cleared', 'cancelled')) AS handled_exceptions
"""

INVOICE = "SELECT * FROM pay.invoice WHERE id = :invoice_id AND company_id = :company_id"

SET_INVOICE_STATUS = "UPDATE pay.invoice SET status = :status WHERE id = :invoice_id"

PENDING_WITHOUT_REQUEST = """
SELECT i.id FROM pay.invoice i
WHERE i.company_id = :company_id AND i.status = 'pending_approval'
  AND NOT EXISTS (SELECT 1 FROM pay.approval_request r
                  WHERE r.subject_type = 'invoice' AND r.subject_id = i.id
                    AND r.status IN ('pending', 'approved'))
"""

APPROVED_NOT_QUEUED = """
SELECT i.id FROM pay.invoice i
WHERE i.company_id = :company_id AND i.status = 'approved'
  AND NOT EXISTS (SELECT 1 FROM pay.outbox_message o
                  WHERE o.aggregate_type = 'invoice' AND o.aggregate_id = i.id)
"""

WITH_DEBIT_NOTE_DECISIONS = """
SELECT DISTINCT m.invoice_id
FROM pay.variance v
JOIN pay.match_run m ON m.id = v.match_run_id AND m.is_current
JOIN pay.invoice i ON i.id = m.invoice_id
WHERE i.company_id = :company_id AND v.resolution = 'debit_note'
  AND i.status IN ('pending_approval', 'approved', 'posting', 'in_erp', 'posted')
"""

# ------------------------------------------------------------------ debit notes

NEW_DEBIT_NOTE_VARIANCES = """
SELECT v.id, v.invoice_line_id, v.variance_type, v.expected_value, v.actual_value,
       v.variance_amount, v.resolved_by, il.description, il.gst_rate, il.unit_price, il.qty
FROM pay.variance v
JOIN pay.match_run m ON m.id = v.match_run_id AND m.is_current
JOIN pay.invoice_line il ON il.id = v.invoice_line_id
WHERE m.invoice_id = :invoice_id AND v.resolution = 'debit_note' AND NOT v.within_tolerance
  AND NOT EXISTS (
      SELECT 1 FROM pay.debit_note_line dl
      JOIN pay.debit_note d ON d.id = dl.debit_note_id AND d.status <> 'cancelled'
      JOIN pay.variance v2 ON v2.id = dl.variance_id
      WHERE dl.invoice_line_id = v.invoice_line_id AND v2.variance_type = v.variance_type)
ORDER BY il.line_no, v.variance_type
"""

LOCK_SERIES = "SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"

LAST_NUMBER = """
SELECT debit_note_no FROM pay.debit_note
WHERE company_id = :company_id AND debit_note_no LIKE :prefix
ORDER BY debit_note_no DESC LIMIT 1
"""

INSERT_DEBIT_NOTE = """
INSERT INTO pay.debit_note
    (company_id, vendor_id, invoice_id, debit_note_no, debit_note_date, reason_summary,
     taxable_amount, cgst_amount, sgst_amount, igst_amount, total_amount, status, created_by)
VALUES (:company_id, :vendor_id, :invoice_id, :number, :date, :reason, :taxable, :cgst, :sgst,
        :igst, :total, 'pending_approval', :created_by)
RETURNING id
"""

INSERT_DEBIT_NOTE_LINE = """
INSERT INTO pay.debit_note_line
    (debit_note_id, line_no, variance_id, invoice_line_id, description, qty, unit_price,
     taxable_amount, gst_rate, cgst_amount, sgst_amount, igst_amount, line_total)
VALUES (:debit_note_id, :line_no, :variance_id, :invoice_line_id, :description, :qty, :unit_price,
        :taxable, :gst_rate, :cgst, :sgst, :igst, :total)
"""

GET_DEBIT_NOTE = """
SELECT d.*, v.erp_no AS vendor_no, v.name AS vendor_name, i.invoice_no, i.invoice_date,
       i.vendor_gstin, i.buyer_gstin, i.erp_posted_document_no AS invoice_posted_no,
       i.status AS invoice_status, c.name AS company_name, u.display_name AS created_by_name
FROM pay.debit_note d
JOIN pay.vendor v ON v.id = d.vendor_id
JOIN pay.invoice i ON i.id = d.invoice_id
JOIN pay.company c ON c.id = d.company_id
LEFT JOIN pay.app_user u ON u.id = d.created_by
WHERE d.id = :debit_note_id AND d.company_id = :company_id
"""

DEBIT_NOTE_LINES = (
    "SELECT * FROM pay.debit_note_line WHERE debit_note_id = :debit_note_id ORDER BY line_no"
)

DEBIT_NOTES_FOR_INVOICE = """
SELECT id, debit_note_no, debit_note_date, total_amount, status, erp_credit_memo_no
FROM pay.debit_note WHERE invoice_id = :invoice_id ORDER BY created_at
"""

LIST_DEBIT_NOTES = """
SELECT d.id, d.debit_note_no, d.debit_note_date, d.reason_summary, d.total_amount, d.status,
       d.erp_credit_memo_no, d.erp_document_no, d.sent_to_vendor_at, v.name AS vendor_name,
       i.invoice_no,
       d.invoice_id, d.vendor_credit_note_no, d.vendor_credit_note_date
FROM pay.debit_note d
JOIN pay.vendor v ON v.id = d.vendor_id
JOIN pay.invoice i ON i.id = d.invoice_id
WHERE d.company_id = :company_id
ORDER BY d.created_at DESC
LIMIT :limit
"""

SET_DEBIT_NOTE_STATUS = """
UPDATE pay.debit_note SET status = :status, updated_at = now()
WHERE id = :debit_note_id AND status = ANY(CAST(:from_statuses AS text[]))
RETURNING id
"""

CANCEL_OPEN_DEBIT_NOTES = """
UPDATE pay.debit_note SET status = 'cancelled', updated_at = now()
WHERE invoice_id = :invoice_id AND status IN ('draft', 'pending_approval')
RETURNING id
"""

MARK_SENT = """
UPDATE pay.debit_note SET status = 'sent_to_vendor', sent_to_vendor_at = now(), updated_at = now()
WHERE id = :debit_note_id AND company_id = :company_id AND status = 'posted'
RETURNING id
"""

APPROVED_DEBIT_NOTES = """
SELECT id FROM pay.debit_note
WHERE invoice_id = :invoice_id AND status = 'approved'
"""

# ------------------------------------------------------------------ posting (outbox)

POSTING_LINES = """
SELECT il.id AS invoice_line_id, il.line_no, il.description, il.qty, il.unit_price,
       il.taxable_amount, il.tds_section,
       il.hsn_sac_code, il.gst_rate, il.item_code_printed, it.erp_no AS item_no,
       a.qty_allocated, po.po_no, pl.erp_line_no AS po_line_no, pl.line_type,
       pl.gl_account_no, pl.gst_group_code, gr.receipt_no, gl.erp_line_no AS receipt_line_no
FROM pay.invoice_line il
LEFT JOIN pay.item it ON it.id = il.item_id
LEFT JOIN pay.match_run m ON m.invoice_id = il.invoice_id AND m.is_current
LEFT JOIN pay.match_allocation a ON a.match_run_id = m.id AND a.invoice_line_id = il.id
LEFT JOIN pay.purchase_order_line pl ON pl.id = a.purchase_order_line_id
LEFT JOIN pay.purchase_order po ON po.id = pl.purchase_order_id
LEFT JOIN pay.goods_receipt_line gl ON gl.id = a.goods_receipt_line_id
LEFT JOIN pay.goods_receipt gr ON gr.id = gl.goods_receipt_id
WHERE il.invoice_id = :invoice_id
ORDER BY il.line_no, gr.receipt_date, gr.receipt_no
"""

# B6a: Division / Location per line, and charges spread over receipt lines (for BC)
POSTING_DIMENSIONS = """
SELECT d.invoice_line_id, d.location_code, d.dimension_1_code, d.dimension_2_code, d.amount,
       d.source
FROM pay.invoice_line_dimension d JOIN pay.invoice_line l ON l.id = d.invoice_line_id
WHERE l.invoice_id = :invoice_id
ORDER BY d.amount DESC
"""

POSTING_CHARGES = """
SELECT c.invoice_line_id, c.amount, c.treatment, gr.receipt_no, gl.erp_line_no AS receipt_line_no
FROM pay.charge_assignment c
JOIN pay.invoice_line l ON l.id = c.invoice_line_id
JOIN pay.goods_receipt_line gl ON gl.id = c.goods_receipt_line_id
JOIN pay.goods_receipt gr ON gr.id = gl.goods_receipt_id
WHERE l.invoice_id = :invoice_id
ORDER BY gr.receipt_no, gl.erp_line_no
"""

INVOICE_IN_ERP = """
UPDATE pay.invoice SET status = 'in_erp', erp_document_no = :document_no
WHERE id = :invoice_id
"""

IN_ERP_BY_DOCUMENT = """
SELECT id FROM pay.invoice
WHERE company_id = :company_id AND status = 'in_erp' AND erp_document_no = :document_no
"""

SENT_WITH_HOLD = """
SELECT CAST(payload ->> 'payment_hold' AS boolean) FROM pay.outbox_message
WHERE aggregate_id = :invoice_id AND message_type = 'post_purchase_invoice'
ORDER BY created_at DESC LIMIT 1
"""

SET_ERP_GST = "UPDATE pay.invoice SET erp_gst_amount = :gst WHERE id = :invoice_id"

INVOICE_FOR_POSTING = """
SELECT i.*, v.erp_no AS vendor_no
FROM pay.invoice i LEFT JOIN pay.vendor v ON v.id = i.vendor_id
WHERE i.id = :invoice_id AND i.company_id = :company_id
"""

INSERT_OUTBOX = """
INSERT INTO pay.outbox_message
    (company_id, message_type, aggregate_type, aggregate_id, payload, idempotency_key)
VALUES (:company_id, :message_type, :aggregate_type, :aggregate_id, CAST(:payload AS jsonb), :key)
ON CONFLICT (idempotency_key) DO NOTHING
RETURNING id
"""

GET_OUTBOX = "SELECT * FROM pay.outbox_message WHERE id = :message_id AND company_id = :company_id"

OUTBOX_PROCESSING = """
UPDATE pay.outbox_message SET status = 'processing', attempts = attempts + 1 WHERE id = :message_id
"""

OUTBOX_SENT = """
UPDATE pay.outbox_message SET status = 'sent', sent_at = now(), last_error = NULL
WHERE id = :message_id
"""

OUTBOX_FAILED = """
UPDATE pay.outbox_message SET status = :status, last_error = :error,
    next_attempt_at = now() WHERE id = :message_id
"""

OUTBOX_RETRY = """
UPDATE pay.outbox_message SET status = 'pending', last_error = NULL, next_attempt_at = now()
WHERE id = :message_id AND status IN ('failed', 'dead')
RETURNING id
"""

OUTBOX_FOR = """
SELECT id, message_type, status, attempts, last_error, created_at, sent_at
FROM pay.outbox_message WHERE aggregate_type = :aggregate_type AND aggregate_id = :aggregate_id
ORDER BY created_at
"""

INVOICE_POSTED = """
UPDATE pay.invoice
SET status = 'posted', erp_document_no = :document_no, erp_posted_document_no = :posted_no,
    posted_at = now()
WHERE id = :invoice_id
"""

# Right after posting, our copy of BC's "quantity invoiced" is updated too (the next sync
# brings the same numbers from BC). Without this, the goods would look billable again until
# then, because posted invoices no longer count as claims.
MARK_RECEIPTS_INVOICED = """
UPDATE pay.goods_receipt_line g SET qty_invoiced = g.qty_invoiced + a.qty
FROM (
    SELECT a.goods_receipt_line_id, sum(a.qty_allocated) AS qty
    FROM pay.match_allocation a JOIN pay.match_run m ON m.id = a.match_run_id AND m.is_current
    WHERE m.invoice_id = :invoice_id AND a.goods_receipt_line_id IS NOT NULL
    GROUP BY a.goods_receipt_line_id
) a
WHERE g.id = a.goods_receipt_line_id
"""

MARK_PO_LINES_INVOICED = """
UPDATE pay.purchase_order_line l SET qty_invoiced = l.qty_invoiced + a.qty
FROM (
    SELECT a.purchase_order_line_id, sum(a.qty_allocated) AS qty
    FROM pay.match_allocation a JOIN pay.match_run m ON m.id = a.match_run_id AND m.is_current
    WHERE m.invoice_id = :invoice_id AND a.goods_receipt_line_id IS NOT NULL
    GROUP BY a.purchase_order_line_id
) a
WHERE l.id = a.purchase_order_line_id
"""

DEBIT_NOTE_POSTED = """
UPDATE pay.debit_note
SET status = 'posted', erp_credit_memo_no = :posted_no,
    erp_document_no = COALESCE(:document_no, erp_document_no), erp_gst_amount = :gst,
    posted_at = now(), updated_at = now()
WHERE id = :debit_note_id
"""

# B6b: credit memo created in BC (ERP_POST_MODE=create), to be posted there
DEBIT_NOTE_IN_ERP = """
UPDATE pay.debit_note SET status = 'in_erp', erp_document_no = :document_no, updated_at = now()
WHERE id = :debit_note_id
"""

DEBIT_NOTES_IN_ERP = """
SELECT id, debit_note_no FROM pay.debit_note WHERE company_id = :company_id AND status = 'in_erp'
"""

CREDIT_MEMO_LINES = """
SELECT dl.line_no, dl.invoice_line_id, dl.description, dl.qty, dl.unit_price, dl.taxable_amount,
       dl.gst_rate, v.variance_type
FROM pay.debit_note_line dl LEFT JOIN pay.variance v ON v.id = dl.variance_id
WHERE dl.debit_note_id = :debit_note_id
ORDER BY dl.line_no
"""

# B6b: invoice lines whose quantity not received is recovered by a debit note
RECOVERED_QUANTITY_LINES = """
SELECT DISTINCT v.invoice_line_id
FROM pay.variance v JOIN pay.match_run m ON m.id = v.match_run_id AND m.is_current
WHERE m.invoice_id = :invoice_id AND v.resolution = 'debit_note' AND NOT v.within_tolerance
  AND v.variance_type IN ('quantity', 'missing_po_line', 'missing_receipt')
"""

BILL_OF_ENTRY = "SELECT * FROM pay.bill_of_entry WHERE invoice_id = :invoice_id"

BOE_IN_ERP = """
UPDATE pay.bill_of_entry SET erp_document_no = :document_no, updated_at = now()
WHERE invoice_id = :invoice_id
"""

SET_ERP_RATE = "UPDATE pay.invoice SET erp_exchange_rate = :rate WHERE id = :invoice_id"

DEAD_FOR_COMPANY = """
SELECT o.id FROM pay.outbox_message o
JOIN pay.invoice_exception e ON e.source_id = o.id AND e.exception_type = 'posting_failed'
WHERE e.id = :exception_id
"""
