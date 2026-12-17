"""SQL for the BC sync, the seed command and the BC screens. Plain strings, no imports.

Parameters are :name (SQLAlchemy text()). Casts are written CAST(x AS type), never x::type,
so they can't be mistaken for parameters. Upserts return "inserted" (true = new row,
false = updated) using PostgreSQL's xmax trick, for the counts in sync_run.
"""

# ------------------------------------------------------------------ connection and seed

SEED_TENANT = """
INSERT INTO pay.tenant (code, name) VALUES (:code, :name)
ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name
RETURNING id
"""

SEED_COMPANY = """
INSERT INTO pay.company (tenant_id, name, legal_name, pan)
VALUES (:tenant_id, :name, :legal_name, :pan)
ON CONFLICT (tenant_id, name) DO UPDATE SET legal_name = EXCLUDED.legal_name
RETURNING id
"""

SEED_CONNECTION = """
INSERT INTO pay.erp_connection
    (company_id, erp_type, environment_name, erp_tenant_id, erp_company_id,
     base_url, auth_client_id, secret_ref)
VALUES (:company_id, 'business_central', :environment_name, :erp_tenant_id, :erp_company_id,
        :base_url, :auth_client_id, :secret_ref)
ON CONFLICT (company_id, erp_type) DO UPDATE SET
    environment_name = EXCLUDED.environment_name,
    erp_tenant_id    = EXCLUDED.erp_tenant_id,
    base_url         = EXCLUDED.base_url,
    auth_client_id   = EXCLUDED.auth_client_id,
    secret_ref       = EXCLUDED.secret_ref
RETURNING id
"""

SET_LOCAL_CURRENCY = """
UPDATE pay.erp_connection SET local_currency = :currency
WHERE id = :connection_id AND local_currency IS DISTINCT FROM :currency
"""

GET_CONNECTION = """
SELECT ec.id, ec.company_id, c.name AS company_name, ec.environment_name, ec.status,
       ec.last_success_at, ec.last_error, ec.last_webhook_at, ec.webhook_subscriptions,
       ec.webhook_checked_at
FROM pay.erp_connection ec
JOIN pay.company c ON c.id = ec.company_id
JOIN pay.tenant t  ON t.id = c.tenant_id
WHERE t.code = :tenant_code AND c.name = :company_name AND ec.erp_type = 'business_central'
"""

MARK_CONNECTION_OK = """
UPDATE pay.erp_connection
SET status = 'active', last_success_at = now(), last_error = NULL
WHERE id = :connection_id
"""

MARK_CONNECTION_ERROR = """
UPDATE pay.erp_connection SET status = 'error', last_error = :error WHERE id = :connection_id
"""

# ------------------------------------------------------------------ runs and cursors

START_RUN = """
INSERT INTO pay.sync_run (erp_connection_id, entity, mode)
VALUES (:connection_id, :entity, :mode)
RETURNING id
"""

FINISH_RUN = """
UPDATE pay.sync_run
SET status = :status, records_read = :records_read, records_written = :records_written,
    error = :error, finished_at = now()
WHERE id = :run_id
"""

GET_CURSOR = """
SELECT cursor_value FROM pay.sync_cursor
WHERE erp_connection_id = :connection_id AND entity = :entity
"""

SET_CURSOR = """
INSERT INTO pay.sync_cursor (erp_connection_id, entity, cursor_value, updated_at)
VALUES (:connection_id, :entity, :cursor_value, now())
ON CONFLICT (erp_connection_id, entity)
DO UPDATE SET cursor_value = EXCLUDED.cursor_value, updated_at = now()
"""

LIST_RUNS = """
SELECT entity, mode, status, records_read, records_written, error, started_at, finished_at
FROM pay.sync_run
WHERE erp_connection_id = :connection_id
ORDER BY started_at DESC
LIMIT :limit
"""

# ------------------------------------------------------------------ lookups (number -> id)

VENDOR_IDS = "SELECT erp_no, id FROM pay.vendor WHERE company_id = :company_id"
ITEM_IDS = "SELECT erp_no, id FROM pay.item WHERE company_id = :company_id"
ORDER_IDS = "SELECT po_no, id FROM pay.purchase_order WHERE company_id = :company_id"
RECEIPT_IDS = "SELECT receipt_no, id FROM pay.goods_receipt WHERE company_id = :company_id"
ORDER_LINE_IDS = """
SELECT po.po_no, pol.erp_line_no, pol.id
FROM pay.purchase_order_line pol
JOIN pay.purchase_order po ON po.id = pol.purchase_order_id
WHERE po.company_id = :company_id
"""

# ------------------------------------------------------------------ upserts

UPSERT_COMPANY_GST_REGISTRATION = """
INSERT INTO pay.company_gst_registration (company_id, gstin, state_code, trade_name)
VALUES (:company_id, :gstin, :state_code, :trade_name)
ON CONFLICT (gstin) DO UPDATE SET
    state_code = EXCLUDED.state_code,
    trade_name = EXCLUDED.trade_name,
    is_active  = true
WHERE pay.company_gst_registration.company_id = EXCLUDED.company_id
RETURNING (xmax = 0) AS inserted
"""

UPSERT_VENDOR = """
INSERT INTO pay.vendor
    (company_id, erp_id, erp_no, name, pan, email, phone_on_file, is_blocked,
     erp_modified_at, msme_category, udyam_no, msme_activity, msme_written_agreement,
     payment_terms_days, e_invoice_applicable, gst_vendor_type, synced_at)
VALUES (:company_id, :erp_id, :erp_no, :name, :pan, :email, :phone_on_file, :is_blocked,
        :erp_modified_at, :msme_category, :udyam_no, :msme_activity, :msme_written_agreement,
        :payment_terms_days, :e_invoice_applicable, :gst_vendor_type, now())
ON CONFLICT (company_id, erp_id) DO UPDATE SET
    gst_vendor_type = EXCLUDED.gst_vendor_type,
    e_invoice_applicable = EXCLUDED.e_invoice_applicable,
    msme_category   = EXCLUDED.msme_category,
    udyam_no        = EXCLUDED.udyam_no,
    msme_activity   = EXCLUDED.msme_activity,
    msme_written_agreement = EXCLUDED.msme_written_agreement,
    payment_terms_days = EXCLUDED.payment_terms_days,
    erp_no          = EXCLUDED.erp_no,
    name            = EXCLUDED.name,
    pan             = EXCLUDED.pan,
    email           = EXCLUDED.email,
    phone_on_file   = EXCLUDED.phone_on_file,
    is_blocked      = EXCLUDED.is_blocked,
    erp_modified_at = EXCLUDED.erp_modified_at,
    synced_at       = now()
RETURNING id, (xmax = 0) AS inserted
"""

UPSERT_VENDOR_GSTIN = """
INSERT INTO pay.vendor_gstin (vendor_id, gstin, state_code, is_primary)
VALUES (:vendor_id, :gstin, :state_code, true)
ON CONFLICT (vendor_id, gstin) DO UPDATE SET is_primary = true
"""

UNSET_OTHER_PRIMARY_GSTINS = """
UPDATE pay.vendor_gstin SET is_primary = false
WHERE vendor_id = :vendor_id AND gstin <> :gstin AND is_primary
"""

UPSERT_VENDOR_BANK_ACCOUNT = """
INSERT INTO pay.vendor_bank_account
    (vendor_id, erp_id, account_hash, account_last4, ifsc, bank_name, source, is_active,
     erp_modified_at, synced_at)
VALUES (:vendor_id, :erp_id, :account_hash, :account_last4, :ifsc, :bank_name, 'erp', true,
        :erp_modified_at, now())
ON CONFLICT (vendor_id, account_hash, ifsc) DO UPDATE SET
    erp_id          = EXCLUDED.erp_id,
    bank_name       = EXCLUDED.bank_name,
    is_active       = true,
    erp_modified_at = EXCLUDED.erp_modified_at,
    synced_at       = now()
RETURNING id, (xmax = 0) AS inserted
"""

# The same BC bank account record now has a different number: keep the old fingerprint
# (history for fraud checks) but mark it inactive.
DEACTIVATE_REPLACED_BANK_ACCOUNTS = """
UPDATE pay.vendor_bank_account SET is_active = false
WHERE vendor_id = :vendor_id AND erp_id = :erp_id AND id <> :keep_id AND is_active
RETURNING account_last4
"""

UPSERT_LOCATION = """
INSERT INTO pay.location (company_id, code, name, state_code, gst_state_code,
                          gst_registration_no, erp_modified_at, synced_at)
VALUES (:company_id, :code, :name, :state_code, :gst_state_code, :gst_registration_no,
        :erp_modified_at, now())
ON CONFLICT (company_id, code) DO UPDATE SET
    name = EXCLUDED.name,
    state_code = EXCLUDED.state_code,
    gst_state_code = EXCLUDED.gst_state_code,
    gst_registration_no = EXCLUDED.gst_registration_no,
    erp_modified_at = EXCLUDED.erp_modified_at,
    synced_at = now()
"""

UPSERT_ITEM_UNIT = """
INSERT INTO pay.item_unit_of_measure (item_id, uom_code, qty_per_base, erp_modified_at, synced_at)
VALUES (:item_id, :uom_code, :qty_per_base, :erp_modified_at, now())
ON CONFLICT (item_id, uom_code) DO UPDATE SET
    qty_per_base = EXCLUDED.qty_per_base,
    erp_modified_at = EXCLUDED.erp_modified_at,
    synced_at = now()
"""

UPSERT_ITEM = """
INSERT INTO pay.item
    (company_id, erp_id, erp_no, description, base_uom, hsn_sac_code, gst_group_code,
     is_blocked, erp_modified_at, synced_at)
VALUES (:company_id, :erp_id, :erp_no, :description, :base_uom, :hsn_sac_code,
        :gst_group_code, :is_blocked, :erp_modified_at, now())
ON CONFLICT (company_id, erp_id) DO UPDATE SET
    erp_no          = EXCLUDED.erp_no,
    description     = EXCLUDED.description,
    base_uom        = EXCLUDED.base_uom,
    hsn_sac_code    = EXCLUDED.hsn_sac_code,
    gst_group_code  = EXCLUDED.gst_group_code,
    is_blocked      = EXCLUDED.is_blocked,
    erp_modified_at = EXCLUDED.erp_modified_at,
    synced_at       = now()
RETURNING (xmax = 0) AS inserted
"""

UPSERT_PURCHASE_ORDER = """
INSERT INTO pay.purchase_order
    (company_id, vendor_id, erp_id, po_no, order_date, status, currency, amount_excl_tax,
     erp_modified_at, synced_at)
VALUES (:company_id, :vendor_id, :erp_id, :po_no, :order_date, :status, :currency,
        :amount_excl_tax, :erp_modified_at, now())
ON CONFLICT (company_id, erp_id) DO UPDATE SET
    vendor_id       = EXCLUDED.vendor_id,
    po_no           = EXCLUDED.po_no,
    order_date      = EXCLUDED.order_date,
    status          = EXCLUDED.status,
    currency        = EXCLUDED.currency,
    amount_excl_tax = EXCLUDED.amount_excl_tax,
    erp_modified_at = EXCLUDED.erp_modified_at,
    synced_at       = now()
RETURNING (xmax = 0) AS inserted
"""

UPSERT_PURCHASE_ORDER_LINE = """
INSERT INTO pay.purchase_order_line
    (purchase_order_id, erp_line_no, line_type, item_id, gl_account_no, description, uom,
     qty_ordered, qty_received, qty_invoiced, unit_cost, line_discount_pct, hsn_sac_code,
     gst_group_code, expected_receipt_date, location_code, dimension_1_code, dimension_2_code,
     synced_at)
VALUES (:purchase_order_id, :erp_line_no, :line_type, :item_id, :gl_account_no, :description,
        :uom, :qty_ordered, :qty_received, :qty_invoiced, :unit_cost, :line_discount_pct,
        :hsn_sac_code, :gst_group_code, :expected_receipt_date, :location_code,
        :dimension_1_code, :dimension_2_code, now())
ON CONFLICT (purchase_order_id, erp_line_no) DO UPDATE SET
    line_type             = EXCLUDED.line_type,
    item_id               = EXCLUDED.item_id,
    gl_account_no         = EXCLUDED.gl_account_no,
    description           = EXCLUDED.description,
    uom                   = EXCLUDED.uom,
    qty_ordered           = EXCLUDED.qty_ordered,
    qty_received          = EXCLUDED.qty_received,
    qty_invoiced          = EXCLUDED.qty_invoiced,
    unit_cost             = EXCLUDED.unit_cost,
    line_discount_pct     = EXCLUDED.line_discount_pct,
    hsn_sac_code          = EXCLUDED.hsn_sac_code,
    gst_group_code        = EXCLUDED.gst_group_code,
    expected_receipt_date = EXCLUDED.expected_receipt_date,
    location_code         = EXCLUDED.location_code,
    dimension_1_code      = EXCLUDED.dimension_1_code,
    dimension_2_code      = EXCLUDED.dimension_2_code,
    synced_at             = now()
RETURNING (xmax = 0) AS inserted
"""

# Full sync only: an open order that BC no longer lists (fully invoiced, or deleted) is
# closed here, not deleted, because invoices in Smart Payables may still refer to it.
CLOSE_MISSING_ORDERS = """
UPDATE pay.purchase_order SET status = 'closed'
WHERE company_id = :company_id
  AND status IN ('open', 'released', 'pending_approval')
  AND NOT (erp_id = ANY(CAST(:seen_ids AS uuid[])))
RETURNING po_no
"""

UPSERT_GOODS_RECEIPT = """
INSERT INTO pay.goods_receipt
    (company_id, vendor_id, purchase_order_id, erp_id, receipt_no, receipt_date,
     vendor_shipment_no, erp_modified_at, synced_at)
VALUES (:company_id, :vendor_id, :purchase_order_id, :erp_id, :receipt_no, :receipt_date,
        :vendor_shipment_no, :erp_modified_at, now())
ON CONFLICT (company_id, erp_id) DO UPDATE SET
    purchase_order_id  = COALESCE(EXCLUDED.purchase_order_id, pay.goods_receipt.purchase_order_id),
    vendor_shipment_no = EXCLUDED.vendor_shipment_no,
    erp_modified_at    = EXCLUDED.erp_modified_at,
    synced_at          = now()
RETURNING (xmax = 0) AS inserted
"""

UPSERT_GOODS_RECEIPT_LINE = """
INSERT INTO pay.goods_receipt_line
    (goods_receipt_id, erp_line_no, purchase_order_line_id, item_id, description, uom,
     qty_received, qty_invoiced, unit_cost, location_code, dimension_1_code, dimension_2_code,
     synced_at)
VALUES (:goods_receipt_id, :erp_line_no, :purchase_order_line_id, :item_id, :description,
        :uom, :qty_received, :qty_invoiced, :unit_cost, :location_code, :dimension_1_code,
        :dimension_2_code, now())
ON CONFLICT (goods_receipt_id, erp_line_no) DO UPDATE SET
    purchase_order_line_id = COALESCE(EXCLUDED.purchase_order_line_id,
                                      pay.goods_receipt_line.purchase_order_line_id),
    qty_invoiced           = EXCLUDED.qty_invoiced,
    location_code          = EXCLUDED.location_code,
    dimension_1_code       = EXCLUDED.dimension_1_code,
    dimension_2_code       = EXCLUDED.dimension_2_code,
    synced_at              = now()
RETURNING (xmax = 0) AS inserted
"""

# ------------------------------------------------------------------ screens

LIST_VENDORS = """
SELECT v.erp_no, v.name, v.pan, v.is_blocked, g.gstin, b.account_last4, b.ifsc, v.synced_at,
       v.msme_category, v.msme_activity, v.udyam_no, v.payment_terms_days, v.no_po_needed,
       v.gst_vendor_type, v.default_location_code, v.default_dimension_1_code,
       v.default_dimension_2_code
FROM pay.vendor v
LEFT JOIN pay.vendor_gstin g ON g.vendor_id = v.id AND g.is_primary
LEFT JOIN LATERAL (
    SELECT account_last4, ifsc FROM pay.vendor_bank_account
    WHERE vendor_id = v.id AND is_active
    ORDER BY first_seen_at DESC LIMIT 1
) b ON true
WHERE v.company_id = :company_id
ORDER BY v.erp_no
"""

SET_NO_PO_NEEDED = """
UPDATE pay.vendor SET no_po_needed = :value
WHERE company_id = :company_id AND erp_no = :erp_no
RETURNING id
"""

SET_VENDOR_DEFAULTS = """
UPDATE pay.vendor SET default_location_code = :location_code,
    default_dimension_1_code = :dimension_1_code, default_dimension_2_code = :dimension_2_code
WHERE company_id = :company_id AND erp_no = :erp_no
RETURNING id
"""

VENDOR_BY_NO = "SELECT id FROM pay.vendor WHERE company_id = :company_id AND erp_no = :erp_no"

LIST_ORDERS = """
SELECT po.id, po.po_no, po.order_date, po.status, po.amount_excl_tax, v.erp_no AS vendor_no,
       v.name AS vendor_name
FROM pay.purchase_order po
JOIN pay.vendor v ON v.id = po.vendor_id
WHERE po.company_id = :company_id
ORDER BY po.po_no
"""

LIST_ORDER_LINES = """
SELECT pol.id, pol.purchase_order_id, pol.erp_line_no, pol.description, pol.uom, pol.qty_ordered,
       pol.qty_received, pol.qty_invoiced, pol.unit_cost, pol.hsn_sac_code, pol.location_code,
       pol.dimension_1_code, pol.dimension_2_code
FROM pay.purchase_order_line pol
JOIN pay.purchase_order po ON po.id = pol.purchase_order_id
WHERE po.company_id = :company_id
ORDER BY pol.purchase_order_id, pol.erp_line_no
"""

LIST_ORDER_RECEIPTS = """
SELECT gr.purchase_order_id, gr.receipt_no, gr.receipt_date, gr.vendor_shipment_no
FROM pay.goods_receipt gr
WHERE gr.company_id = :company_id AND gr.purchase_order_id IS NOT NULL
ORDER BY gr.receipt_date, gr.receipt_no
"""


# A8: payments read back from BC's posted purchase invoices (vendor ledger).
COMPANY_OF_CONNECTION = "SELECT id, tenant_id, name FROM pay.company WHERE id = :company_id"

UPDATE_INVOICE_PAYMENT = """
UPDATE pay.invoice
SET amount_paid = :amount_paid, payment_status = :payment_status, last_paid_at = :last_paid_at
WHERE company_id = :company_id AND erp_posted_document_no = :posted_no
  AND (amount_paid, payment_status, last_paid_at) IS DISTINCT FROM
      (CAST(:amount_paid AS numeric), CAST(:payment_status AS text),
       CAST(:last_paid_at AS timestamptz))
RETURNING id
"""

# ------------------------------------------------------------------ webhooks (B0)

WEBHOOK_RECEIVED = """
UPDATE pay.erp_connection SET last_webhook_at = now() WHERE id = :connection_id
"""

WEBHOOK_STATE = """
UPDATE pay.erp_connection
SET webhook_subscriptions = CAST(:subscriptions AS jsonb), webhook_checked_at = now()
WHERE id = :connection_id
"""
