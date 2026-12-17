"""SQL for exceptions, duplicate decisions and bank-change decisions."""

INSERT_EXCEPTION = """
INSERT INTO pay.invoice_exception
    (company_id, invoice_id, exception_type, source_table, source_id, severity, summary,
     assigned_role, sla_due_at)
VALUES (:company_id, :invoice_id, :exception_type, :source_table, :source_id, :severity, :summary,
        :assigned_role, now() + make_interval(hours => :sla_hours))
RETURNING id
"""

# B3: who holds an exception from when (every hand-off), for ageing "time per team".
# clock_timestamp(), not now(): now() is the same for everything in one transaction, so two
# hand-offs saved together would get the same time and could come back in either order.
INSERT_ASSIGNMENT = """
INSERT INTO pay.exception_assignment
    (exception_id, assigned_role, assigned_user_id, assigned_by, note, from_at)
VALUES (:exception_id, :role, :user_id, :by, :note, clock_timestamp())
"""

REASSIGN = """
UPDATE pay.invoice_exception
SET assigned_role = :role, assigned_user_id = :user_id, updated_at = now(),
    status = CASE WHEN CAST(:user_id AS uuid) IS NULL AND status = 'in_progress' THEN 'open'
                  ELSE status END
WHERE id = :exception_id AND status IN ('open', 'in_progress', 'waiting_vendor')
RETURNING id
"""

ASSIGNMENTS = """
SELECT a.assigned_role, a.from_at, a.note, u.display_name AS user_name,
       b.display_name AS by_name
FROM pay.exception_assignment a
LEFT JOIN pay.app_user u ON u.id = a.assigned_user_id
LEFT JOIN pay.app_user b ON b.id = a.assigned_by
WHERE a.exception_id = :exception_id
ORDER BY a.from_at
"""

USER_IN_ROLE = """
SELECT u.id, u.display_name FROM pay.app_user u
JOIN pay.user_company_role r ON r.user_id = u.id AND r.company_id = :company_id
WHERE u.id = :user_id AND u.is_active AND r.role IN (:role, 'admin')
LIMIT 1
"""

# People who can hold an exception, per team (for the "assign to" list)
TEAM_MEMBERS = """
SELECT u.id, u.display_name, array_agg(r.role ORDER BY r.role) AS roles
FROM pay.app_user u
JOIN pay.user_company_role r ON r.user_id = u.id AND r.company_id = :company_id
WHERE u.is_active
GROUP BY u.id
ORDER BY u.display_name
"""

OPEN_FOR_INVOICE = """
SELECT * FROM pay.invoice_exception
WHERE invoice_id = :invoice_id AND status IN ('open', 'in_progress', 'waiting_vendor')
"""

LATEST_OF_TYPE = """
SELECT * FROM pay.invoice_exception
WHERE invoice_id = :invoice_id AND exception_type = :exception_type
ORDER BY created_at DESC LIMIT 1
"""

UPDATE_SUMMARY = """
UPDATE pay.invoice_exception SET summary = :summary, updated_at = now() WHERE id = :exception_id
"""

CLOSE = """
UPDATE pay.invoice_exception
SET status = :status, resolution_code = :code, resolution_note = :note, resolved_by = :user_id,
    resolved_at = now(), updated_at = now()
WHERE id = :exception_id AND status IN ('open', 'in_progress', 'waiting_vendor')
RETURNING id
"""

WAIT = """
UPDATE pay.invoice_exception
SET status = 'waiting_vendor', assigned_user_id = COALESCE(assigned_user_id, :user_id),
    updated_at = now()
WHERE id = :exception_id
"""

TAKE = """
UPDATE pay.invoice_exception
SET status = 'in_progress', assigned_user_id = :user_id, updated_at = now()
WHERE id = :exception_id AND status IN ('open', 'in_progress', 'waiting_vendor')
RETURNING id
"""

GET = """
SELECT e.*, u.display_name AS assigned_user_name, r.display_name AS resolved_by_name
FROM pay.invoice_exception e
LEFT JOIN pay.app_user u ON u.id = e.assigned_user_id
LEFT JOIN pay.app_user r ON r.id = e.resolved_by
WHERE e.id = :exception_id AND e.company_id = :company_id
"""

LIST = """
SELECT e.id, e.invoice_id, e.exception_type, e.severity, e.status, e.summary, e.assigned_role,
       e.sla_due_at, e.created_at, e.resolved_at, e.resolution_code, e.escalation_level,
       u.display_name AS assigned_user_name,
       i.invoice_no, i.grand_total, i.status AS invoice_status,
       COALESCE(v.name, i.vendor_name_printed) AS vendor_name
FROM pay.invoice_exception e
JOIN pay.invoice i ON i.id = e.invoice_id
LEFT JOIN pay.vendor v ON v.id = i.vendor_id
LEFT JOIN pay.app_user u ON u.id = e.assigned_user_id
WHERE e.company_id = :company_id
  AND (CAST(:open_only AS boolean) IS NULL
       OR (CAST(:open_only AS boolean) AND e.status IN ('open', 'in_progress', 'waiting_vendor'))
       OR (NOT CAST(:open_only AS boolean) AND e.status IN ('resolved', 'waived')))
  AND (CAST(:roles AS text[]) IS NULL
       OR e.assigned_role = ANY(CAST(:roles AS text[]))
       OR (e.escalation_level >= 1 AND 'ap_manager' = ANY(CAST(:roles AS text[])))
       OR ('finance_head' = ANY(CAST(:roles AS text[]))
           AND (e.escalation_level >= 2
                OR (e.escalation_level >= 1 AND e.assigned_role = 'ap_manager'))))
ORDER BY (e.status IN ('resolved', 'waived')), e.sla_due_at NULLS LAST, e.created_at DESC
LIMIT :limit
"""

FOR_INVOICE = """
SELECT e.id, e.exception_type, e.severity, e.status, e.summary, e.assigned_role, e.sla_due_at,
       e.resolution_code, e.resolution_note, e.resolved_at
FROM pay.invoice_exception e
WHERE e.invoice_id = :invoice_id
ORDER BY e.created_at
"""

INSERT_COMMENT = """
INSERT INTO pay.exception_comment (exception_id, author_user_id, body)
VALUES (:exception_id, :user_id, :body)
"""

COMMENTS = """
SELECT c.body, c.created_at, COALESCE(u.display_name, 'System') AS author
FROM pay.exception_comment c LEFT JOIN pay.app_user u ON u.id = c.author_user_id
WHERE c.exception_id = :exception_id
ORDER BY c.created_at
"""

LATEST_RESULTS = """
SELECT r.check_code, r.outcome, r.severity, r.message, r.details, l.line_no
FROM pay.validation_result r
LEFT JOIN pay.invoice_line l ON l.id = r.invoice_line_id
WHERE r.validation_run_id = (
    SELECT id FROM pay.validation_run WHERE invoice_id = :invoice_id
    ORDER BY started_at DESC LIMIT 1)
ORDER BY CASE r.outcome WHEN 'fail' THEN 0 WHEN 'warn' THEN 1 WHEN 'pass' THEN 2 ELSE 3 END,
         r.check_code, l.line_no
"""

LATEST_RUN = """
SELECT id, outcome, started_at, finished_at FROM pay.validation_run
WHERE invoice_id = :invoice_id ORDER BY started_at DESC LIMIT 1
"""

INVOICE_SUMMARY = """
SELECT i.id, i.invoice_no, i.invoice_date, i.grand_total, i.taxable_amount, i.po_reference,
       i.status, i.payment_hold, i.payment_hold_reason, i.vendor_gstin, i.bank_account_last4,
       i.bank_ifsc, i.vendor_id, i.created_at, d.original_filename,
       v.erp_no AS vendor_no, COALESCE(v.name, i.vendor_name_printed) AS vendor_name
FROM pay.invoice i
LEFT JOIN pay.vendor v ON v.id = i.vendor_id
LEFT JOIN pay.document d ON d.id = i.document_id
WHERE i.id = :invoice_id AND i.company_id = :company_id
"""

CANDIDATES = """
SELECT d.id, d.candidate_invoice_id, d.score, d.reasons, d.decision, d.decided_at,
       u.display_name AS decided_by_name
FROM pay.duplicate_candidate d LEFT JOIN pay.app_user u ON u.id = d.decided_by
WHERE d.invoice_id = :invoice_id
ORDER BY d.score DESC
"""

DECIDE_CANDIDATE = """
UPDATE pay.duplicate_candidate
SET decision = :decision, decided_by = :user_id, decided_at = now()
WHERE id = :candidate_id AND invoice_id = :invoice_id
RETURNING candidate_invoice_id
"""

ALERT_FOR_EXCEPTION = """
SELECT a.*, v.name AS vendor_name, v.erp_no AS vendor_no, v.phone_on_file
FROM pay.bank_change_alert a JOIN pay.vendor v ON v.id = a.vendor_id
WHERE a.id = :alert_id AND a.company_id = :company_id
"""

VERIFICATIONS = """
SELECT b.id, b.status, b.name_at_bank, b.name_match_score, b.provider_ref, b.requested_at,
       u.display_name AS requested_by_name
FROM pay.bank_verification b LEFT JOIN pay.app_user u ON u.id = b.requested_by
WHERE b.vendor_id = :vendor_id AND b.account_hash = :hash
ORDER BY b.requested_at DESC
"""

INSERT_VERIFICATION = """
INSERT INTO pay.bank_verification
    (company_id, vendor_id, account_hash, account_last4, ifsc, provider, provider_ref, status,
     name_at_bank, name_match_score, raw_response, requested_by, completed_at)
VALUES (:company_id, :vendor_id, :hash, :last4, :ifsc, :provider, :reference, :status,
        :name_at_bank, :score, CAST(:raw AS jsonb), :user_id, now())
RETURNING id
"""

DECIDE_ALERT = """
UPDATE pay.bank_change_alert
SET status = :status, verification_method = :method, bank_verification_id = :verification_id,
    verified_by = :user_id, verified_at = now(), notes = :note, updated_at = now()
WHERE id = :alert_id AND status = 'open'
RETURNING id
"""

SET_INVOICE_STATUS = """
UPDATE pay.invoice SET status = :status WHERE id = :invoice_id AND company_id = :company_id
"""

CLEAR_PAYMENT_HOLD = """
UPDATE pay.invoice SET payment_hold = false, payment_hold_reason = NULL WHERE id = :invoice_id
"""

# ------------------------------------------------------------------ ageing (B3)

AGEING_ROWS = """
SELECT e.id, e.invoice_id, e.exception_type, e.severity, e.status, e.summary, e.assigned_role,
       e.sla_due_at, e.created_at, e.resolved_at, e.resolution_code, e.resolution_note,
       e.escalation_level, u.display_name AS assigned_user_name,
       i.invoice_no, i.invoice_date, i.grand_total,
       COALESCE(v.name, i.vendor_name_printed) AS vendor_name, v.erp_no AS vendor_no
FROM pay.invoice_exception e
JOIN pay.invoice i ON i.id = e.invoice_id
LEFT JOIN pay.vendor v ON v.id = i.vendor_id
LEFT JOIN pay.app_user u ON u.id = e.assigned_user_id
WHERE e.company_id = :company_id
  AND ((CAST(:closed AS boolean) = false AND e.status IN ('open', 'in_progress', 'waiting_vendor'))
       OR (CAST(:closed AS boolean) AND e.status IN ('resolved', 'waived')
           AND e.resolved_at >= now() - make_interval(days => :days)))
ORDER BY e.created_at
"""

AGEING_ASSIGNMENTS = """
SELECT exception_id, assigned_role, from_at FROM pay.exception_assignment
WHERE exception_id = ANY(CAST(:ids AS uuid[]))
ORDER BY exception_id, from_at
"""
