"""SQL for matching. Plain strings; :params; CAST(x AS type)."""

# Claims on PO quantities count for invoices not yet posted to BC (validating, exception,
# pending_approval, approved, posting); after posting, BC's own "quantity invoiced" covers them.

GET_INVOICE = "SELECT * FROM pay.invoice WHERE id = :invoice_id AND company_id = :company_id"

GET_LINES = "SELECT * FROM pay.invoice_line WHERE invoice_id = :invoice_id ORDER BY line_no"

# The vendor's PO lines that can be invoiced (not cancelled/closed POs).
PO_LINES = """
SELECT l.id, po.po_no, po.order_date, l.erp_line_no AS line_no, l.line_type, l.item_id,
       l.description, l.hsn_sac_code AS hsn, l.unit_cost, l.line_discount_pct AS discount_pct,
       l.qty_ordered, l.qty_received, l.qty_invoiced, l.uom
FROM pay.purchase_order_line l
JOIN pay.purchase_order po ON po.id = l.purchase_order_id
WHERE po.company_id = :company_id AND po.vendor_id = :vendor_id
  AND po.status NOT IN ('cancelled', 'closed')
ORDER BY po.order_date, po.po_no, l.erp_line_no
"""

# Receipt lines of those PO lines, with what's left: not invoiced in BC, minus what our
# other open invoices have claimed.
RECEIPT_LINES = """
SELECT g.id, g.purchase_order_line_id, r.receipt_no, r.receipt_date, g.qty_not_invoiced,
       COALESCE((
           SELECT sum(a.qty_allocated)
           FROM pay.match_allocation a
           JOIN pay.match_run m ON m.id = a.match_run_id AND m.is_current
           JOIN pay.invoice i ON i.id = m.invoice_id
           WHERE a.goods_receipt_line_id = g.id AND i.id <> :invoice_id
             AND i.status IN ('validating', 'exception', 'pending_approval', 'approved', 'posting')
       ), 0) AS claimed
FROM pay.goods_receipt_line g
JOIN pay.goods_receipt r ON r.id = g.goods_receipt_id
WHERE g.purchase_order_line_id = ANY(CAST(:po_line_ids AS uuid[]))
"""

RETIRE_RUNS = (
    "UPDATE pay.match_run SET is_current = false WHERE invoice_id = :invoice_id AND is_current"
)

INSERT_RUN = """
INSERT INTO pay.match_run (invoice_id, match_type, status, tolerance_snapshot)
VALUES (:invoice_id, 'three_way', :status, CAST(:tolerance AS jsonb))
RETURNING id
"""

INSERT_ALLOCATION = """
INSERT INTO pay.match_allocation
    (match_run_id, invoice_line_id, purchase_order_line_id, goods_receipt_line_id, qty_allocated,
     amount_allocated, method, confidence)
VALUES (:run_id, :invoice_line_id, :po_line_id, :receipt_id, :qty, :amount, :method, :confidence)
"""

INSERT_VARIANCE = """
INSERT INTO pay.variance
    (match_run_id, invoice_line_id, variance_type, expected_value, actual_value, variance_amount,
     variance_pct, within_tolerance, resolution, resolved_by, resolved_at)
VALUES (:run_id, :invoice_line_id, :variance_type, :expected, :actual, :amount, :pct, :within,
        :resolution, :resolved_by, :resolved_at)
"""

# A decision taken on the same difference in an earlier run (accepted, debit note...).
PREVIOUS_DECISION = """
SELECT v.resolution, v.resolved_by, v.resolved_at
FROM pay.variance v JOIN pay.match_run m ON m.id = v.match_run_id
WHERE m.invoice_id = :invoice_id AND v.invoice_line_id = :invoice_line_id
  AND v.variance_type = :variance_type AND v.resolution <> 'pending'
ORDER BY v.created_at DESC
LIMIT 1
"""

SET_STATUS = "UPDATE pay.invoice SET status = :status WHERE id = :invoice_id"

# ------------------------------------------------------------------ screens

CURRENT_RUN = """
SELECT id, status, match_type, tolerance_snapshot, created_at
FROM pay.match_run WHERE invoice_id = :invoice_id AND is_current
"""

RUN_ALLOCATIONS = """
SELECT a.invoice_line_id, il.line_no, a.qty_allocated, a.amount_allocated, a.method, a.confidence,
       po.po_no, pl.erp_line_no AS po_line_no, pl.description AS po_description,
       pl.unit_cost, pl.line_discount_pct, pl.qty_ordered, pl.qty_received, pl.qty_invoiced,
       gr.receipt_no, gr.receipt_date
FROM pay.match_allocation a
JOIN pay.invoice_line il ON il.id = a.invoice_line_id
JOIN pay.purchase_order_line pl ON pl.id = a.purchase_order_line_id
JOIN pay.purchase_order po ON po.id = pl.purchase_order_id
LEFT JOIN pay.goods_receipt_line gl ON gl.id = a.goods_receipt_line_id
LEFT JOIN pay.goods_receipt gr ON gr.id = gl.goods_receipt_id
WHERE a.match_run_id = :run_id
ORDER BY il.line_no, gr.receipt_date, gr.receipt_no
"""

RUN_VARIANCES = """
SELECT v.id, v.invoice_line_id, il.line_no, il.description, il.gst_rate, v.variance_type,
       v.expected_value, v.actual_value, v.variance_amount, v.variance_pct, v.within_tolerance,
       v.resolution, v.resolved_at, u.display_name AS resolved_by_name
FROM pay.variance v
LEFT JOIN pay.invoice_line il ON il.id = v.invoice_line_id
LEFT JOIN pay.app_user u ON u.id = v.resolved_by
WHERE v.match_run_id = :run_id
ORDER BY il.line_no, v.variance_type
"""

SET_VARIANCE_RESOLUTION = """
UPDATE pay.variance SET resolution = :resolution, resolved_by = :user_id, resolved_at = now()
WHERE match_run_id = :run_id AND variance_type = ANY(CAST(:types AS text[]))
  AND NOT within_tolerance AND resolution IN ('pending', 'awaiting_receipt')
RETURNING id, variance_amount, invoice_line_id
"""

# PO lines for the "pick a different PO line" list on the invoice screen.
PICKABLE_PO_LINES = """
SELECT l.id, po.po_no, l.erp_line_no AS line_no, l.description, l.unit_cost, l.qty_ordered,
       l.qty_received, l.qty_invoiced, l.uom
FROM pay.purchase_order_line l
JOIN pay.purchase_order po ON po.id = l.purchase_order_id
WHERE po.company_id = :company_id AND po.vendor_id = :vendor_id
  AND po.status NOT IN ('cancelled', 'closed')
ORDER BY po.order_date, po.po_no, l.erp_line_no
"""

SET_MANUAL_PO_LINE = """
UPDATE pay.invoice_line SET manual_po_line_id = :po_line_id
WHERE invoice_id = :invoice_id AND line_no = :line_no
RETURNING id
"""

# Invoices waiting for goods to be received (re-matched after every BC sync).
WAITING_FOR_RECEIPT = """
SELECT DISTINCT e.invoice_id
FROM pay.invoice_exception e JOIN pay.invoice i ON i.id = e.invoice_id
WHERE e.company_id = :company_id AND e.exception_type IN ('missing_receipt', 'quantity_variance')
  AND e.status IN ('open', 'in_progress', 'waiting_vendor') AND i.status = 'exception'
"""

# How much of each PO line our open invoices have claimed (Purchase orders tab).
CLAIMED_BY_PO_LINE = """
SELECT a.purchase_order_line_id, sum(a.qty_allocated) AS claimed
FROM pay.match_allocation a
JOIN pay.match_run m ON m.id = a.match_run_id AND m.is_current
JOIN pay.invoice i ON i.id = m.invoice_id
WHERE i.company_id = :company_id
  AND i.status IN ('validating', 'exception', 'pending_approval', 'approved', 'posting')
GROUP BY a.purchase_order_line_id
"""
