-- =====================================================================
-- Smart Payables System - database schema
-- Target: PostgreSQL 16 (local and Azure Database for PostgreSQL Flexible Server)
--
-- Run as pay_owner, connected to the smart_payables database:
--   psql -h <host> -U pay_owner -d smart_payables -f sql\02_schema.sql
-- (Later this becomes the first Alembic migration; after that, every change
--  goes through Alembic.)
--
-- Conventions
--   * Every table lives in schema "pay".
--   * Primary keys: uuid (gen_random_uuid()), except audit_log (bigint).
--   * Money: numeric(18,2) via domain pay.money. Never float.
--   * Status columns: text + CHECK lists (easy to extend in a migration,
--     unlike PostgreSQL enum types).
--   * Tables copied from Business Central keep erp_id (BC SystemId),
--     erp_modified_at and synced_at. BC stays the system of record.
--   * Invoice rows store what the VENDOR billed, even when it is wrong.
--     Wrong tax type, wrong rate, etc. are recorded as validation results,
--     not blocked by constraints.
--   * Full bank account numbers are never stored: only a salted hash
--     (for comparison) and the last 4 digits (for display).
--
-- Sections
--   0. Extensions, schema, domains, helper functions
--   1. Tenancy, companies, users
--   2. Reference data (GST states, HSN/SAC rates, GSTIN lookups)
--   3. ERP connection and sync
--   4. Master data mirrored from BC (vendors, items, POs, receipts)
--   5. Documents and invoices (incl. line-level extraction)
--   6. Validation (GST and other checks)
--   7. Matching (PO / receipt / invoice) and variances
--   8. Duplicates and bank fraud controls
--   9. GSTR-2B and ITC reconciliation
--  10. Rules, exceptions, approvals
--  11. Debit notes
--  12. Integration outbox and audit log
--  13. Triggers and views
-- =====================================================================

\set ON_ERROR_STOP on

-- ---------------------------------------------------------------------
-- 0. Extensions, schema, domains, helpers
-- ---------------------------------------------------------------------
-- Both are "trusted" extensions: the database owner can create them.
-- On Azure they must first be allowlisted (server parameter azure.extensions).
CREATE EXTENSION IF NOT EXISTS citext;    -- case-insensitive emails
CREATE EXTENSION IF NOT EXISTS pg_trgm;   -- fuzzy matching (duplicates, descriptions)

CREATE SCHEMA IF NOT EXISTS pay;
SET search_path = pay, public;

-- 15 characters: 2-digit state code, PAN, entity number, 'Z', checksum
CREATE DOMAIN pay.gstin AS text
    CHECK (VALUE ~ '^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$');
CREATE DOMAIN pay.pan AS text
    CHECK (VALUE ~ '^[A-Z]{5}[0-9]{4}[A-Z]$');
CREATE DOMAIN pay.ifsc AS text
    CHECK (VALUE ~ '^[A-Z]{4}0[A-Z0-9]{6}$');
CREATE DOMAIN pay.money    AS numeric(18,2);
CREATE DOMAIN pay.quantity AS numeric(18,4);
CREATE DOMAIN pay.tax_rate AS numeric(7,4)          -- a percentage, e.g. 18.0000
    CHECK (VALUE >= 0 AND VALUE <= 100);
CREATE DOMAIN pay.confidence AS numeric(5,4)        -- 0.0000 to 1.0000
    CHECK (VALUE >= 0 AND VALUE <= 1);

-- Keeps updated_at current on every UPDATE (attached in section 13).
CREATE FUNCTION pay.set_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END $$;

-- Indian financial year of a date: Apr 2026 - Mar 2027 => 2026.
CREATE FUNCTION pay.indian_fiscal_year(d date) RETURNS smallint
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT (CASE WHEN extract(month FROM d) >= 4
                 THEN extract(year FROM d)
                 ELSE extract(year FROM d) - 1 END)::smallint
$$;

-- Normalises a document number for duplicate checks:
-- 'INV/2026/778', 'inv-2026-778', 'INV 2026 778' => 'INV2026778'
CREATE FUNCTION pay.normalize_doc_no(s text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT upper(regexp_replace(coalesce(s, ''), '[^A-Za-z0-9]', '', 'g'))
$$;

-- ---------------------------------------------------------------------
-- 1. Tenancy, companies, users
-- ---------------------------------------------------------------------
-- A tenant = one customer organisation (for multi-customer SaaS later).
CREATE TABLE pay.tenant (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code        text NOT NULL UNIQUE,                 -- short id, e.g. 'sharma'
    name        text NOT NULL,
    status      text NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'suspended', 'closed')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- A company = one legal entity = one BC company.
CREATE TABLE pay.company (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid NOT NULL REFERENCES pay.tenant(id),
    name            text NOT NULL,
    legal_name      text NOT NULL,
    pan             pay.pan,
    base_currency   char(3) NOT NULL DEFAULT 'INR',
    is_active       boolean NOT NULL DEFAULT true,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, name)
);

CREATE TABLE pay.app_user (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL REFERENCES pay.tenant(id),
    entra_object_id  uuid UNIQUE,                     -- Microsoft Entra ID user
    email            citext NOT NULL,
    display_name     text NOT NULL,
    phone            text,
    is_active        boolean NOT NULL DEFAULT true,
    last_login_at    timestamptz,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, email)
);

-- What a user may do in each company.
CREATE TABLE pay.user_company_role (
    user_id     uuid NOT NULL REFERENCES pay.app_user(id) ON DELETE CASCADE,
    company_id  uuid NOT NULL REFERENCES pay.company(id) ON DELETE CASCADE,
    role        text NOT NULL CHECK (role IN (
                    'admin', 'ap_clerk', 'ap_manager', 'approver', 'purchase',
                    'stores', 'vendor_master', 'tax', 'finance_head', 'viewer')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, company_id, role)
);

-- Approver on leave => delegate acts for them between the dates.
CREATE TABLE pay.user_delegation (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id           uuid NOT NULL REFERENCES pay.app_user(id),
    delegate_user_id  uuid NOT NULL REFERENCES pay.app_user(id),
    valid_from        date NOT NULL,
    valid_to          date NOT NULL,
    reason            text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CHECK (valid_to >= valid_from),
    CHECK (user_id <> delegate_user_id)
);

-- ---------------------------------------------------------------------
-- 2. Reference data
-- ---------------------------------------------------------------------
CREATE TABLE pay.gst_state (
    code       char(2) PRIMARY KEY,                   -- first 2 digits of a GSTIN
    name       text NOT NULL,
    is_active  boolean NOT NULL DEFAULT true          -- false = legacy code
);

-- The company's own GST registrations (buyer GSTINs), one per state.
CREATE TABLE pay.company_gst_registration (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id            uuid NOT NULL REFERENCES pay.company(id),
    gstin                 pay.gstin NOT NULL UNIQUE,
    state_code            char(2) NOT NULL REFERENCES pay.gst_state(code),
    trade_name            text,
    address               text,
    is_default            boolean NOT NULL DEFAULT false,
    is_active             boolean NOT NULL DEFAULT true,
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    CHECK (substr(gstin, 1, 2) = state_code)
);

CREATE TABLE pay.hsn_sac (
    code         varchar(8) PRIMARY KEY,              -- 4, 6 or 8 digits
    kind         text NOT NULL CHECK (kind IN ('hsn', 'sac')),
    description  text NOT NULL
);

-- GST rates change over time (e.g. the September 2025 rate restructuring),
-- so every rate has an effective period.
CREATE TABLE pay.hsn_sac_rate (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hsn_sac_code     varchar(8) NOT NULL REFERENCES pay.hsn_sac(code),
    gst_rate         pay.tax_rate NOT NULL,
    cess_rate        pay.tax_rate NOT NULL DEFAULT 0,
    effective_from   date NOT NULL,
    effective_to     date,                            -- null = still in force
    source_note      text,                            -- notification reference
    UNIQUE (hsn_sac_code, effective_from),
    CHECK (effective_to IS NULL OR effective_to >= effective_from)
);

-- Cache of GST portal lookups (via GSP), shared by all tenants.
CREATE TABLE pay.gstin_lookup (
    gstin              pay.gstin PRIMARY KEY,
    legal_name         text,
    trade_name         text,
    status             text NOT NULL CHECK (status IN (
                           'active', 'cancelled', 'suspended', 'inactive', 'not_found')),
    taxpayer_type      text,                          -- regular, composition, SEZ ...
    state_code         char(2) REFERENCES pay.gst_state(code),
    registration_date  date,
    cancellation_date  date,
    e_invoice_enabled  boolean,
    raw_response       jsonb,
    checked_at         timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------
-- 3. ERP connection and sync
-- ---------------------------------------------------------------------
CREATE TABLE pay.erp_connection (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id         uuid NOT NULL REFERENCES pay.company(id),
    erp_type           text NOT NULL DEFAULT 'business_central'
                       CHECK (erp_type IN ('business_central')),   -- tally, sap_b1 later
    environment_name   text NOT NULL,                 -- BC environment, e.g. 'Production'
    erp_tenant_id      uuid,                          -- customer's Entra tenant
    erp_company_id     uuid NOT NULL,                 -- BC company SystemId
    base_url           text NOT NULL,
    auth_client_id     uuid NOT NULL,                 -- Entra app registration
    secret_ref         text NOT NULL,                 -- Key Vault secret NAME, never the secret
    status             text NOT NULL DEFAULT 'active'
                       CHECK (status IN ('active', 'disabled', 'error')),
    last_success_at    timestamptz,
    last_error         text,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, erp_type)
);

CREATE TABLE pay.sync_run (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    erp_connection_id   uuid NOT NULL REFERENCES pay.erp_connection(id),
    entity              text NOT NULL CHECK (entity IN (
                            'vendor', 'vendor_bank_account', 'item', 'purchase_order',
                            'goods_receipt', 'vendor_ledger', 'gst_setup')),
    mode                text NOT NULL CHECK (mode IN ('full', 'delta', 'webhook')),
    status              text NOT NULL DEFAULT 'running'
                        CHECK (status IN ('running', 'succeeded', 'partial', 'failed')),
    records_read        integer NOT NULL DEFAULT 0,
    records_written     integer NOT NULL DEFAULT 0,
    error               text,
    started_at          timestamptz NOT NULL DEFAULT now(),
    finished_at         timestamptz
);
CREATE INDEX ix_sync_run_conn_started ON pay.sync_run (erp_connection_id, started_at DESC);

-- Where the next delta sync starts (usually a lastModifiedDateTime).
CREATE TABLE pay.sync_cursor (
    erp_connection_id  uuid NOT NULL REFERENCES pay.erp_connection(id) ON DELETE CASCADE,
    entity             text NOT NULL,
    cursor_value       text NOT NULL,
    updated_at         timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (erp_connection_id, entity)
);

-- ---------------------------------------------------------------------
-- 4. Master data mirrored from Business Central
-- ---------------------------------------------------------------------
CREATE TABLE pay.vendor (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id          uuid NOT NULL REFERENCES pay.company(id),
    erp_id              uuid NOT NULL,                -- BC SystemId
    erp_no              text NOT NULL,                -- BC "No."
    name                text NOT NULL,
    pan                 pay.pan,
    email               citext,
    phone_on_file       text,                         -- used for bank-change callbacks
    msme_category       text NOT NULL DEFAULT 'none'
                        CHECK (msme_category IN ('none', 'micro', 'small', 'medium')),
    udyam_no            text,
    payment_terms_days  smallint,
    is_blocked          boolean NOT NULL DEFAULT false,
    erp_modified_at     timestamptz,
    synced_at           timestamptz NOT NULL DEFAULT now(),
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, erp_id),
    UNIQUE (company_id, erp_no)
);
CREATE INDEX ix_vendor_name_trgm ON pay.vendor USING gin (name gin_trgm_ops);

-- A vendor can be registered in several states.
CREATE TABLE pay.vendor_gstin (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    vendor_id        uuid NOT NULL REFERENCES pay.vendor(id) ON DELETE CASCADE,
    gstin            pay.gstin NOT NULL,
    state_code       char(2) NOT NULL REFERENCES pay.gst_state(code),
    is_primary       boolean NOT NULL DEFAULT false,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (vendor_id, gstin),
    CHECK (substr(gstin, 1, 2) = state_code)
);
CREATE INDEX ix_vendor_gstin_gstin ON pay.vendor_gstin (gstin);

-- Bank accounts known for a vendor (from BC, or first seen on an invoice).
CREATE TABLE pay.vendor_bank_account (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    vendor_id             uuid NOT NULL REFERENCES pay.vendor(id) ON DELETE CASCADE,
    erp_id                uuid,                       -- null if not in BC yet
    account_hash          text NOT NULL,              -- salted SHA-256 of the account number
    account_last4         char(4) NOT NULL,
    ifsc                  pay.ifsc NOT NULL,
    bank_name             text,
    account_holder_name   text,
    source                text NOT NULL DEFAULT 'erp'
                          CHECK (source IN ('erp', 'invoice', 'vendor_portal')),
    verification_status   text NOT NULL DEFAULT 'unverified'
                          CHECK (verification_status IN (
                              'unverified', 'pending', 'verified', 'failed')),
    verified_at           timestamptz,
    is_active             boolean NOT NULL DEFAULT true,
    first_seen_at         timestamptz NOT NULL DEFAULT now(),
    erp_modified_at       timestamptz,
    synced_at             timestamptz,
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    UNIQUE (vendor_id, account_hash, ifsc)
);

CREATE TABLE pay.item (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id       uuid NOT NULL REFERENCES pay.company(id),
    erp_id           uuid NOT NULL,
    erp_no           text NOT NULL,
    description      text NOT NULL,
    base_uom         text NOT NULL,
    hsn_sac_code     varchar(8) REFERENCES pay.hsn_sac(code),
    gst_group_code   text,                            -- BC India "GST Group Code"
    is_blocked       boolean NOT NULL DEFAULT false,
    erp_modified_at  timestamptz,
    synced_at        timestamptz NOT NULL DEFAULT now(),
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, erp_id),
    UNIQUE (company_id, erp_no)
);
CREATE INDEX ix_item_description_trgm ON pay.item USING gin (description gin_trgm_ops);

CREATE TABLE pay.purchase_order (
    id                        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id                uuid NOT NULL REFERENCES pay.company(id),
    vendor_id                 uuid NOT NULL REFERENCES pay.vendor(id),
    buyer_gst_registration_id uuid REFERENCES pay.company_gst_registration(id),
    erp_id                    uuid NOT NULL,
    po_no                     text NOT NULL,
    order_date                date NOT NULL,
    status                    text NOT NULL CHECK (status IN (
                                  'open', 'released', 'pending_approval', 'closed', 'cancelled')),
    currency                  char(3) NOT NULL DEFAULT 'INR',
    amount_excl_tax           pay.money,
    erp_modified_at           timestamptz,
    synced_at                 timestamptz NOT NULL DEFAULT now(),
    created_at                timestamptz NOT NULL DEFAULT now(),
    updated_at                timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, erp_id),
    UNIQUE (company_id, po_no)
);
CREATE INDEX ix_po_vendor_open ON pay.purchase_order (vendor_id)
    WHERE status IN ('open', 'released');

CREATE TABLE pay.purchase_order_line (
    id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    purchase_order_id      uuid NOT NULL REFERENCES pay.purchase_order(id) ON DELETE CASCADE,
    erp_line_no            integer NOT NULL,          -- BC "Line No."
    line_type              text NOT NULL CHECK (line_type IN (
                               'item', 'gl_account', 'fixed_asset', 'charge', 'resource')),
    item_id                uuid REFERENCES pay.item(id),
    gl_account_no          text,
    description            text NOT NULL,
    uom                    text,
    qty_ordered            pay.quantity NOT NULL,
    qty_received           pay.quantity NOT NULL DEFAULT 0,
    qty_invoiced           pay.quantity NOT NULL DEFAULT 0,
    -- received but not yet invoiced: what an invoice can still be matched to
    qty_received_not_invoiced pay.quantity
                           GENERATED ALWAYS AS (qty_received - qty_invoiced) STORED,
    unit_cost              numeric(18,4) NOT NULL,
    line_discount_pct      pay.tax_rate NOT NULL DEFAULT 0,
    hsn_sac_code           varchar(8) REFERENCES pay.hsn_sac(code),
    gst_group_code         text,
    gst_rate               pay.tax_rate,
    expected_receipt_date  date,
    synced_at              timestamptz NOT NULL DEFAULT now(),
    UNIQUE (purchase_order_id, erp_line_no)
);
CREATE INDEX ix_pol_item ON pay.purchase_order_line (item_id);

-- Posted purchase receipts (GRNs).
CREATE TABLE pay.goods_receipt (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id          uuid NOT NULL REFERENCES pay.company(id),
    vendor_id           uuid NOT NULL REFERENCES pay.vendor(id),
    purchase_order_id   uuid REFERENCES pay.purchase_order(id),
    erp_id              uuid NOT NULL,
    receipt_no          text NOT NULL,
    receipt_date        date NOT NULL,
    vendor_shipment_no  text,                         -- delivery challan number
    erp_modified_at     timestamptz,
    synced_at           timestamptz NOT NULL DEFAULT now(),
    created_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, erp_id),
    UNIQUE (company_id, receipt_no)
);

CREATE TABLE pay.goods_receipt_line (
    id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    goods_receipt_id        uuid NOT NULL REFERENCES pay.goods_receipt(id) ON DELETE CASCADE,
    erp_line_no             integer NOT NULL,
    purchase_order_line_id  uuid REFERENCES pay.purchase_order_line(id),
    item_id                 uuid REFERENCES pay.item(id),
    description             text NOT NULL,
    uom                     text,
    qty_received            pay.quantity NOT NULL,
    qty_invoiced            pay.quantity NOT NULL DEFAULT 0,
    qty_not_invoiced        pay.quantity
                            GENERATED ALWAYS AS (qty_received - qty_invoiced) STORED,
    unit_cost               numeric(18,4),
    synced_at               timestamptz NOT NULL DEFAULT now(),
    UNIQUE (goods_receipt_id, erp_line_no)
);
CREATE INDEX ix_grl_pol ON pay.goods_receipt_line (purchase_order_line_id);

-- ---------------------------------------------------------------------
-- 5. Documents and invoices
-- ---------------------------------------------------------------------
-- Every file received, before we know what it is.
CREATE TABLE pay.document (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id          uuid NOT NULL REFERENCES pay.tenant(id),
    company_id         uuid REFERENCES pay.company(id),   -- set once identified
    source_channel     text NOT NULL CHECK (source_channel IN (
                           'email', 'upload', 'vendor_portal', 'api', 'e_invoice_json')),
    source_ref         text,                          -- e.g. email Message-ID
    sender_email       citext,
    original_filename  text NOT NULL,
    content_type       text NOT NULL,
    blob_path          text NOT NULL,                 -- Azure Blob / Azurite path
    sha256             char(64) NOT NULL,
    size_bytes         bigint NOT NULL CHECK (size_bytes > 0),
    page_count         smallint,
    document_type      text NOT NULL DEFAULT 'unknown' CHECK (document_type IN (
                           'unknown', 'invoice', 'credit_note', 'debit_note', 'not_an_invoice')),
    status             text NOT NULL DEFAULT 'received' CHECK (status IN (
                           'received', 'extracting', 'extracted', 'failed', 'ignored')),
    received_at        timestamptz NOT NULL DEFAULT now(),
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, sha256)                        -- the exact same file twice = duplicate
);
CREATE INDEX ix_document_status ON pay.document (status, received_at);

-- One row per OCR / AI pass over a document.
CREATE TABLE pay.extraction_run (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id           uuid NOT NULL REFERENCES pay.document(id) ON DELETE CASCADE,
    provider              text NOT NULL CHECK (provider IN (
                              'azure_document_intelligence', 'azure_openai',
                              'e_invoice_qr', 'manual', 'fake')),
    model_id              text,
    model_version         text,
    status                text NOT NULL DEFAULT 'running'
                          CHECK (status IN ('running', 'succeeded', 'failed')),
    pages_processed       smallint,
    raw_result_blob_path  text,                       -- full JSON kept in Blob, not here
    error                 text,
    started_at            timestamptz NOT NULL DEFAULT now(),
    finished_at           timestamptz
);
CREATE INDEX ix_extraction_run_doc ON pay.extraction_run (document_id);

-- The invoice as the vendor billed it.
CREATE TABLE pay.invoice (
    id                        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id                uuid NOT NULL REFERENCES pay.company(id),
    document_id               uuid REFERENCES pay.document(id),
    vendor_id                 uuid REFERENCES pay.vendor(id),      -- null until identified
    buyer_gst_registration_id uuid REFERENCES pay.company_gst_registration(id),
    document_type             text NOT NULL DEFAULT 'invoice'
                              CHECK (document_type IN ('invoice', 'credit_note', 'debit_note')),

    -- as printed
    vendor_name_printed       text,
    vendor_gstin              text,                   -- raw: may be invalid, checked in section 6
    buyer_gstin               text,
    invoice_no                text NOT NULL,
    invoice_no_normalized     text GENERATED ALWAYS AS (pay.normalize_doc_no(invoice_no)) STORED,
    invoice_date              date NOT NULL,
    fiscal_year               smallint GENERATED ALWAYS AS (pay.indian_fiscal_year(invoice_date)) STORED,
    due_date                  date,
    po_reference              text,                   -- PO number(s) as printed
    place_of_supply_state     char(2) REFERENCES pay.gst_state(code),
    supply_type               text CHECK (supply_type IN (
                                  'intra_state', 'inter_state', 'import', 'sez')),
    reverse_charge            boolean NOT NULL DEFAULT false,
    currency                  char(3) NOT NULL DEFAULT 'INR',
    exchange_rate             numeric(18,6) NOT NULL DEFAULT 1,

    -- amounts as billed
    taxable_amount            pay.money NOT NULL DEFAULT 0,
    cgst_amount               pay.money NOT NULL DEFAULT 0,
    sgst_amount               pay.money NOT NULL DEFAULT 0,
    igst_amount               pay.money NOT NULL DEFAULT 0,
    cess_amount               pay.money NOT NULL DEFAULT 0,
    tcs_amount                pay.money NOT NULL DEFAULT 0,
    round_off                 pay.money NOT NULL DEFAULT 0,
    grand_total               pay.money NOT NULL,

    -- TDS we deduct (decided by rules)
    tds_section               varchar(10),            -- e.g. '194C', '194J', '194Q'
    tds_rate                  pay.tax_rate,
    tds_amount                pay.money,

    -- e-invoice
    irn                       char(64),
    irn_ack_no                text,
    irn_ack_date              timestamptz,
    irn_status                text NOT NULL DEFAULT 'not_checked' CHECK (irn_status IN (
                                  'not_checked', 'not_required', 'verified',
                                  'unverified', 'missing', 'invalid')),

    -- bank details printed on the invoice (never the full number)
    bank_account_hash         text,
    bank_account_last4        char(4),
    bank_ifsc                 text,

    -- processing
    extraction_confidence     pay.confidence,
    status                    text NOT NULL DEFAULT 'draft' CHECK (status IN (
                                  'draft', 'validating', 'needs_review', 'exception',
                                  'pending_approval', 'approved', 'posting', 'posted',
                                  'rejected', 'duplicate', 'cancelled')),
    itc_status                text NOT NULL DEFAULT 'not_checked' CHECK (itc_status IN (
                                  'not_checked', 'matched', 'mismatch', 'missing_in_2b',
                                  'not_eligible', 'claimed')),
    payment_hold              boolean NOT NULL DEFAULT false,
    payment_hold_reason       text,

    -- Business Central
    erp_document_no           text,                   -- draft purchase invoice no.
    erp_posted_document_no    text,                   -- posted purchase invoice no.
    posted_at                 timestamptz,

    -- payment (read back from BC vendor ledger)
    payment_status            text NOT NULL DEFAULT 'unpaid'
                              CHECK (payment_status IN ('unpaid', 'partially_paid', 'paid')),
    amount_paid               pay.money NOT NULL DEFAULT 0,
    last_paid_at              timestamptz,
    msme_pay_by_date          date,                   -- 45-day limit, section 43B(h)

    created_by                uuid REFERENCES pay.app_user(id),
    created_at                timestamptz NOT NULL DEFAULT now(),
    updated_at                timestamptz NOT NULL DEFAULT now(),
    CHECK (grand_total >= 0),
    CHECK (amount_paid >= 0)
);
-- Exact duplicate guard: same vendor + same normalised number + same FY,
-- ignoring invoices already rejected, marked duplicate or cancelled.
CREATE UNIQUE INDEX ux_invoice_no_per_vendor_fy ON pay.invoice
    (company_id, vendor_id, document_type, invoice_no_normalized, fiscal_year)
    WHERE vendor_id IS NOT NULL AND status NOT IN ('rejected', 'duplicate', 'cancelled');
-- Fuzzy duplicate search ('INV2026778' vs 'INV202677B').
CREATE INDEX ix_invoice_no_trgm ON pay.invoice USING gin (invoice_no_normalized gin_trgm_ops);
CREATE INDEX ix_invoice_vendor_date ON pay.invoice (vendor_id, invoice_date);
CREATE INDEX ix_invoice_status ON pay.invoice (company_id, status);
CREATE INDEX ix_invoice_vendor_gstin ON pay.invoice (vendor_gstin, invoice_no_normalized);

CREATE TABLE pay.invoice_line (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_id          uuid NOT NULL REFERENCES pay.invoice(id) ON DELETE CASCADE,
    line_no             smallint NOT NULL,
    description         text NOT NULL,
    item_code_printed   text,
    item_id             uuid REFERENCES pay.item(id),   -- our best match
    hsn_sac_code        varchar(8),                     -- as printed (may be wrong)
    qty                 pay.quantity,
    uom                 text,
    unit_price          numeric(18,4),
    discount_amount     pay.money NOT NULL DEFAULT 0,
    taxable_amount      pay.money NOT NULL,
    gst_rate            pay.tax_rate,
    cgst_amount         pay.money NOT NULL DEFAULT 0,
    sgst_amount         pay.money NOT NULL DEFAULT 0,
    igst_amount         pay.money NOT NULL DEFAULT 0,
    cess_amount         pay.money NOT NULL DEFAULT 0,
    line_total          pay.money NOT NULL,
    UNIQUE (invoice_id, line_no)
);

-- Field-level extraction results: confidence, position on the page, corrections.
CREATE TABLE pay.extracted_field (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_id         uuid NOT NULL REFERENCES pay.invoice(id) ON DELETE CASCADE,
    invoice_line_id    uuid REFERENCES pay.invoice_line(id) ON DELETE CASCADE,
    extraction_run_id  uuid REFERENCES pay.extraction_run(id),
    field_name         text NOT NULL,                 -- 'invoice_no', 'qty', 'hsn_sac_code' ...
    raw_value          text,
    normalized_value   text,
    confidence         pay.confidence,
    page_no            smallint,
    bounding_box       jsonb,                         -- polygon to highlight in the viewer
    corrected_value    text,
    corrected_by       uuid REFERENCES pay.app_user(id),
    corrected_at       timestamptz
);
CREATE INDEX ix_extracted_field_invoice ON pay.extracted_field (invoice_id);

-- ---------------------------------------------------------------------
-- 6. Validation
-- ---------------------------------------------------------------------
CREATE TABLE pay.validation_run (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_id   uuid NOT NULL REFERENCES pay.invoice(id) ON DELETE CASCADE,
    outcome      text CHECK (outcome IN ('passed', 'warnings', 'failed')),
    started_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz
);
CREATE INDEX ix_validation_run_invoice ON pay.validation_run (invoice_id, started_at DESC);

-- One row per check, e.g. GSTIN_FORMAT, GSTIN_ACTIVE, TAX_TYPE, HSN_RATE,
-- BUYER_GSTIN, IRN_REQUIRED, ARITHMETIC, VENDOR_PAN, BANK_ACCOUNT.
CREATE TABLE pay.validation_result (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    validation_run_id  uuid NOT NULL REFERENCES pay.validation_run(id) ON DELETE CASCADE,
    invoice_id         uuid NOT NULL REFERENCES pay.invoice(id) ON DELETE CASCADE,
    invoice_line_id    uuid REFERENCES pay.invoice_line(id) ON DELETE CASCADE,
    check_code         varchar(50) NOT NULL,
    outcome            text NOT NULL CHECK (outcome IN ('pass', 'warn', 'fail', 'skipped')),
    severity           text NOT NULL DEFAULT 'info' CHECK (severity IN (
                           'info', 'low', 'medium', 'high', 'critical')),
    message            text NOT NULL,
    details            jsonb,                         -- expected vs actual etc.
    created_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_validation_result_invoice ON pay.validation_result (invoice_id);
CREATE INDEX ix_validation_result_failed ON pay.validation_result (check_code)
    WHERE outcome = 'fail';

-- ---------------------------------------------------------------------
-- 7. Matching and variances
-- ---------------------------------------------------------------------
CREATE TABLE pay.match_run (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_id          uuid NOT NULL REFERENCES pay.invoice(id) ON DELETE CASCADE,
    match_type          text NOT NULL CHECK (match_type IN ('two_way', 'three_way', 'none')),
    status              text NOT NULL CHECK (status IN (
                            'matched', 'within_tolerance', 'variance', 'unmatched', 'manual')),
    tolerance_snapshot  jsonb,                        -- tolerances used, for audit
    is_current          boolean NOT NULL DEFAULT true,
    created_at          timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ux_match_run_current ON pay.match_run (invoice_id) WHERE is_current;

-- Which invoice quantity went to which PO line and receipt line.
-- Many rows per invoice line = one line split over several POs / GRNs.
CREATE TABLE pay.match_allocation (
    id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    match_run_id            uuid NOT NULL REFERENCES pay.match_run(id) ON DELETE CASCADE,
    invoice_line_id         uuid NOT NULL REFERENCES pay.invoice_line(id) ON DELETE CASCADE,
    purchase_order_line_id  uuid NOT NULL REFERENCES pay.purchase_order_line(id),
    goods_receipt_line_id   uuid REFERENCES pay.goods_receipt_line(id),   -- null for 2-way
    qty_allocated           pay.quantity NOT NULL CHECK (qty_allocated > 0),
    amount_allocated        pay.money NOT NULL,
    method                  text NOT NULL DEFAULT 'auto'
                            CHECK (method IN ('auto', 'suggested', 'manual')),
    confidence              pay.confidence
);
CREATE INDEX ix_match_alloc_run ON pay.match_allocation (match_run_id);
CREATE INDEX ix_match_alloc_grl ON pay.match_allocation (goods_receipt_line_id);

CREATE TABLE pay.variance (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    match_run_id      uuid NOT NULL REFERENCES pay.match_run(id) ON DELETE CASCADE,
    invoice_line_id   uuid REFERENCES pay.invoice_line(id) ON DELETE CASCADE,
    variance_type     text NOT NULL CHECK (variance_type IN (
                          'price', 'quantity', 'tax_rate', 'missing_receipt',
                          'missing_po_line', 'extra_charge')),
    expected_value    numeric(18,4),
    actual_value      numeric(18,4),
    variance_amount   pay.money NOT NULL,             -- taxable value of the difference
    variance_pct      numeric(9,4),
    within_tolerance  boolean NOT NULL,
    resolution        text NOT NULL DEFAULT 'pending' CHECK (resolution IN (
                          'pending', 'accepted', 'debit_note', 'po_amended',
                          'awaiting_receipt', 'waived')),
    resolved_by       uuid REFERENCES pay.app_user(id),
    resolved_at       timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_variance_run ON pay.variance (match_run_id);

-- ---------------------------------------------------------------------
-- 8. Duplicates and bank fraud controls
-- ---------------------------------------------------------------------
CREATE TABLE pay.duplicate_candidate (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    invoice_id            uuid NOT NULL REFERENCES pay.invoice(id) ON DELETE CASCADE,
    candidate_invoice_id  uuid NOT NULL REFERENCES pay.invoice(id) ON DELETE CASCADE,
    score                 pay.confidence NOT NULL,
    reasons               jsonb NOT NULL,             -- e.g. {"invoice_no":0.92,"amount":"equal"}
    decision              text NOT NULL DEFAULT 'pending'
                          CHECK (decision IN ('pending', 'duplicate', 'not_duplicate')),
    decided_by            uuid REFERENCES pay.app_user(id),
    decided_at            timestamptz,
    created_at            timestamptz NOT NULL DEFAULT now(),
    CHECK (invoice_id <> candidate_invoice_id),
    UNIQUE (invoice_id, candidate_invoice_id)
);

-- Penny-drop / account verification calls.
CREATE TABLE pay.bank_verification (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id         uuid NOT NULL REFERENCES pay.company(id),
    vendor_id          uuid NOT NULL REFERENCES pay.vendor(id),
    account_hash       text NOT NULL,
    account_last4      char(4) NOT NULL,
    ifsc               pay.ifsc NOT NULL,
    provider           text NOT NULL,
    provider_ref       text,
    status             text NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'success', 'failed', 'error')),
    name_at_bank       text,
    name_match_score   pay.confidence,
    raw_response       jsonb,
    requested_by       uuid REFERENCES pay.app_user(id),
    requested_at       timestamptz NOT NULL DEFAULT now(),
    completed_at       timestamptz
);
CREATE INDEX ix_bank_verification_vendor ON pay.bank_verification (vendor_id, requested_at DESC);

-- Raised when an invoice or a BC sync shows a bank account we have not verified.
CREATE TABLE pay.bank_change_alert (
    id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id             uuid NOT NULL REFERENCES pay.company(id),
    vendor_id              uuid NOT NULL REFERENCES pay.vendor(id),
    invoice_id             uuid REFERENCES pay.invoice(id),
    previous_account_last4 char(4),
    new_account_hash       text NOT NULL,
    new_account_last4      char(4) NOT NULL,
    new_ifsc               text,
    detected_from          text NOT NULL CHECK (detected_from IN ('invoice', 'erp_sync')),
    status                 text NOT NULL DEFAULT 'open' CHECK (status IN (
                               'open', 'verified_genuine', 'rejected_fraud', 'dismissed')),
    verification_method    text CHECK (verification_method IN (
                               'phone_callback', 'bank_verification', 'vendor_portal', 'other')),
    bank_verification_id   uuid REFERENCES pay.bank_verification(id),
    verified_by            uuid REFERENCES pay.app_user(id),
    verified_at            timestamptz,
    notes                  text,
    created_at             timestamptz NOT NULL DEFAULT now(),
    updated_at             timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_bank_alert_open ON pay.bank_change_alert (company_id) WHERE status = 'open';

-- ---------------------------------------------------------------------
-- 9. GSTR-2B and ITC reconciliation
-- ---------------------------------------------------------------------
-- One GSTR-2B statement per buyer GSTIN per month.
CREATE TABLE pay.gstr2b_return (
    id                          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_gst_registration_id uuid NOT NULL REFERENCES pay.company_gst_registration(id),
    return_period               char(6) NOT NULL CHECK (return_period ~ '^20[0-9]{2}(0[1-9]|1[0-2])$'), -- YYYYMM
    generated_on                date,
    source                      text NOT NULL CHECK (source IN ('gsp', 'upload')),
    status                      text NOT NULL DEFAULT 'downloaded' CHECK (status IN (
                                    'downloaded', 'reconciling', 'reconciled', 'failed')),
    entry_count                 integer,
    raw_blob_path               text,
    downloaded_at               timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_gst_registration_id, return_period)
);

CREATE TABLE pay.gstr2b_entry (
    id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    gstr2b_return_id        uuid NOT NULL REFERENCES pay.gstr2b_return(id) ON DELETE CASCADE,
    return_section          varchar(20) NOT NULL,     -- B2B, B2BA, CDNR, IMPG ...
    supplier_gstin          text NOT NULL,
    supplier_name           text,
    document_type           text NOT NULL CHECK (document_type IN ('invoice', 'credit_note', 'debit_note')),
    document_no             text NOT NULL,
    document_no_normalized  text GENERATED ALWAYS AS (pay.normalize_doc_no(document_no)) STORED,
    document_date           date NOT NULL,
    place_of_supply         char(2),
    reverse_charge          boolean NOT NULL DEFAULT false,
    taxable_amount          pay.money NOT NULL,
    igst_amount             pay.money NOT NULL DEFAULT 0,
    cgst_amount             pay.money NOT NULL DEFAULT 0,
    sgst_amount             pay.money NOT NULL DEFAULT 0,
    cess_amount             pay.money NOT NULL DEFAULT 0,
    itc_available           boolean NOT NULL DEFAULT true,
    itc_unavailable_reason  text,
    supplier_filing_date    date
);
CREATE INDEX ix_gstr2b_entry_lookup ON pay.gstr2b_entry (supplier_gstin, document_no_normalized);
CREATE INDEX ix_gstr2b_entry_return ON pay.gstr2b_entry (gstr2b_return_id);

-- Result of matching our invoices against GSTR-2B.
CREATE TABLE pay.itc_reconciliation (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id        uuid NOT NULL REFERENCES pay.company(id),
    return_period     char(6) NOT NULL,
    invoice_id        uuid REFERENCES pay.invoice(id),
    gstr2b_entry_id   uuid REFERENCES pay.gstr2b_entry(id),
    status            text NOT NULL CHECK (status IN (
                          'matched', 'amount_mismatch', 'date_mismatch', 'gstin_mismatch',
                          'missing_in_2b', 'missing_in_books', 'itc_unavailable')),
    tax_difference    pay.money NOT NULL DEFAULT 0,   -- our tax minus 2B tax
    details           jsonb,
    is_current        boolean NOT NULL DEFAULT true,
    reconciled_at     timestamptz NOT NULL DEFAULT now(),
    CHECK (invoice_id IS NOT NULL OR gstr2b_entry_id IS NOT NULL)
);
CREATE INDEX ix_itc_recon_invoice ON pay.itc_reconciliation (invoice_id) WHERE is_current;
CREATE INDEX ix_itc_recon_period ON pay.itc_reconciliation (company_id, return_period, status)
    WHERE is_current;

-- ---------------------------------------------------------------------
-- 10. Rules, exceptions, approvals
-- ---------------------------------------------------------------------
-- GoRules ZEN decision files (JDM JSON), versioned per company.
-- company_id null = system default used when a company has none.
CREATE TABLE pay.rule_set (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id    uuid REFERENCES pay.company(id),
    rule_key      text NOT NULL CHECK (rule_key IN (
                      'approval_matrix', 'match_tolerance', 'exception_routing',
                      'tds_section', 'duplicate_threshold', 'auto_approval')),
    version       integer NOT NULL CHECK (version > 0),
    content       jsonb NOT NULL,                     -- the ZEN JDM document
    status        text NOT NULL DEFAULT 'draft'
                  CHECK (status IN ('draft', 'published', 'retired')),
    notes         text,
    created_by    uuid REFERENCES pay.app_user(id),
    published_by  uuid REFERENCES pay.app_user(id),
    published_at  timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now()
);
-- uuid-nil stands for "system default" so the unique rules also cover null company_id.
CREATE UNIQUE INDEX ux_rule_set_version ON pay.rule_set
    (coalesce(company_id, '00000000-0000-0000-0000-000000000000'::uuid), rule_key, version);
CREATE UNIQUE INDEX ux_rule_set_one_published ON pay.rule_set
    (coalesce(company_id, '00000000-0000-0000-0000-000000000000'::uuid), rule_key)
    WHERE status = 'published';

CREATE TABLE pay.invoice_exception (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id        uuid NOT NULL REFERENCES pay.company(id),
    invoice_id        uuid NOT NULL REFERENCES pay.invoice(id) ON DELETE CASCADE,
    exception_type    text NOT NULL CHECK (exception_type IN (
                          'gst', 'duplicate', 'bank_change', 'price_variance',
                          'quantity_variance', 'missing_po', 'missing_receipt',
                          'vendor_unknown', 'low_confidence', 'itc_risk',
                          'msme_due', 'posting_failed', 'other')),
    source_table      text,                           -- e.g. 'variance', 'validation_result'
    source_id         uuid,                           -- row that caused it
    severity          text NOT NULL DEFAULT 'medium' CHECK (severity IN (
                          'low', 'medium', 'high', 'critical')),
    status            text NOT NULL DEFAULT 'open' CHECK (status IN (
                          'open', 'in_progress', 'waiting_vendor', 'resolved', 'waived')),
    summary           text NOT NULL,
    assigned_role     text,
    assigned_user_id  uuid REFERENCES pay.app_user(id),
    sla_due_at        timestamptz,
    escalation_level  smallint NOT NULL DEFAULT 0,
    escalated_at      timestamptz,
    resolution_code   text,
    resolution_note   text,
    resolved_by       uuid REFERENCES pay.app_user(id),
    resolved_at       timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    CHECK ((status IN ('resolved', 'waived')) = (resolved_at IS NOT NULL))
);
CREATE INDEX ix_exception_queue ON pay.invoice_exception (company_id, assigned_role, sla_due_at)
    WHERE status IN ('open', 'in_progress', 'waiting_vendor');
CREATE INDEX ix_exception_invoice ON pay.invoice_exception (invoice_id);

CREATE TABLE pay.exception_comment (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    exception_id    uuid NOT NULL REFERENCES pay.invoice_exception(id) ON DELETE CASCADE,
    author_user_id  uuid REFERENCES pay.app_user(id),   -- null = system
    body            text NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_exception_comment ON pay.exception_comment (exception_id, created_at);

CREATE TABLE pay.approval_request (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id    uuid NOT NULL REFERENCES pay.company(id),
    subject_type  text NOT NULL CHECK (subject_type IN ('invoice', 'debit_note')),
    subject_id    uuid NOT NULL,
    rule_set_id   uuid REFERENCES pay.rule_set(id),   -- the approval matrix version used
    amount        pay.money NOT NULL,
    status        text NOT NULL DEFAULT 'pending' CHECK (status IN (
                      'pending', 'approved', 'rejected', 'cancelled')),
    requested_at  timestamptz NOT NULL DEFAULT now(),
    completed_at  timestamptz
);
CREATE INDEX ix_approval_request_subject ON pay.approval_request (subject_type, subject_id);

CREATE TABLE pay.approval_step (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    approval_request_id  uuid NOT NULL REFERENCES pay.approval_request(id) ON DELETE CASCADE,
    step_no              smallint NOT NULL,           -- same number = parallel approvers
    approver_role        text,
    approver_user_id     uuid REFERENCES pay.app_user(id),
    acted_by_user_id     uuid REFERENCES pay.app_user(id),   -- differs when a delegate acted
    decision             text NOT NULL DEFAULT 'pending' CHECK (decision IN (
                             'pending', 'approved', 'rejected', 'skipped')),
    channel              text CHECK (channel IN ('web', 'teams', 'email')),
    comment              text,
    due_at               timestamptz,
    decided_at           timestamptz,
    created_at           timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_approval_step_inbox ON pay.approval_step (approver_user_id)
    WHERE decision = 'pending';

-- ---------------------------------------------------------------------
-- 11. Debit notes (posted to BC as purchase credit memos)
-- ---------------------------------------------------------------------
CREATE TABLE pay.debit_note (
    id                       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id               uuid NOT NULL REFERENCES pay.company(id),
    vendor_id                uuid NOT NULL REFERENCES pay.vendor(id),
    invoice_id               uuid NOT NULL REFERENCES pay.invoice(id),
    debit_note_no            text NOT NULL,
    debit_note_date          date NOT NULL,
    reason_summary           text NOT NULL,
    taxable_amount           pay.money NOT NULL,
    cgst_amount              pay.money NOT NULL DEFAULT 0,
    sgst_amount              pay.money NOT NULL DEFAULT 0,
    igst_amount              pay.money NOT NULL DEFAULT 0,
    cess_amount              pay.money NOT NULL DEFAULT 0,
    total_amount             pay.money NOT NULL,
    status                   text NOT NULL DEFAULT 'draft' CHECK (status IN (
                                 'draft', 'pending_approval', 'approved', 'posted',
                                 'sent_to_vendor', 'vendor_credit_note_received', 'cancelled')),
    erp_credit_memo_no       text,
    posted_at                timestamptz,
    sent_to_vendor_at        timestamptz,
    vendor_credit_note_no    text,
    vendor_credit_note_date  date,
    created_by               uuid REFERENCES pay.app_user(id),
    created_at               timestamptz NOT NULL DEFAULT now(),
    updated_at               timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, debit_note_no),
    CHECK (total_amount = taxable_amount + cgst_amount + sgst_amount + igst_amount + cess_amount)
);
CREATE INDEX ix_debit_note_invoice ON pay.debit_note (invoice_id);

CREATE TABLE pay.debit_note_line (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    debit_note_id    uuid NOT NULL REFERENCES pay.debit_note(id) ON DELETE CASCADE,
    line_no          smallint NOT NULL,
    variance_id      uuid REFERENCES pay.variance(id),
    invoice_line_id  uuid REFERENCES pay.invoice_line(id),
    description      text NOT NULL,
    qty              pay.quantity,
    unit_price       numeric(18,4),
    taxable_amount   pay.money NOT NULL,
    gst_rate         pay.tax_rate NOT NULL,
    cgst_amount      pay.money NOT NULL DEFAULT 0,
    sgst_amount      pay.money NOT NULL DEFAULT 0,
    igst_amount      pay.money NOT NULL DEFAULT 0,
    cess_amount      pay.money NOT NULL DEFAULT 0,
    line_total       pay.money NOT NULL,
    UNIQUE (debit_note_id, line_no)
);

-- ---------------------------------------------------------------------
-- 12. Integration outbox and audit log
-- ---------------------------------------------------------------------
-- Every write to BC goes through here (transactional outbox):
-- the worker sends it, retries on failure, and never posts twice.
CREATE TABLE pay.outbox_message (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id        uuid NOT NULL REFERENCES pay.company(id),
    message_type      text NOT NULL CHECK (message_type IN (
                          'create_purchase_invoice', 'post_purchase_invoice',
                          'create_credit_memo', 'update_invoice_status',
                          'set_payment_hold', 'release_payment_hold')),
    aggregate_type    text NOT NULL,                  -- 'invoice', 'debit_note'
    aggregate_id      uuid NOT NULL,
    payload           jsonb NOT NULL,
    idempotency_key   text NOT NULL UNIQUE,
    status            text NOT NULL DEFAULT 'pending' CHECK (status IN (
                          'pending', 'processing', 'sent', 'failed', 'dead')),
    attempts          smallint NOT NULL DEFAULT 0,
    next_attempt_at   timestamptz NOT NULL DEFAULT now(),
    last_error        text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    sent_at           timestamptz
);
CREATE INDEX ix_outbox_due ON pay.outbox_message (next_attempt_at)
    WHERE status IN ('pending', 'failed');

-- Append-only: the app role may INSERT and SELECT, never UPDATE or DELETE.
CREATE TABLE pay.audit_log (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at    timestamptz NOT NULL DEFAULT now(),
    tenant_id      uuid REFERENCES pay.tenant(id),
    company_id     uuid REFERENCES pay.company(id),
    actor_type     text NOT NULL CHECK (actor_type IN ('user', 'system', 'job')),
    actor_user_id  uuid REFERENCES pay.app_user(id),
    action         text NOT NULL,                     -- 'invoice.approved', 'field.corrected' ...
    entity_type    text NOT NULL,
    entity_id      uuid,
    before_data    jsonb,
    after_data     jsonb,
    request_id     text,
    ip_address     inet
);
CREATE INDEX ix_audit_entity ON pay.audit_log (entity_type, entity_id);
CREATE INDEX ix_audit_company_time ON pay.audit_log (company_id, occurred_at DESC);

-- ---------------------------------------------------------------------
-- 13. Triggers and views
-- ---------------------------------------------------------------------
-- Attach set_updated_at() to every pay table that has an updated_at column.
DO $$
DECLARE t record;
BEGIN
    FOR t IN
        SELECT c.table_name
        FROM information_schema.columns c
        JOIN information_schema.tables tb
          ON tb.table_schema = c.table_schema AND tb.table_name = c.table_name
        WHERE c.table_schema = 'pay' AND c.column_name = 'updated_at'
          AND tb.table_type = 'BASE TABLE'
    LOOP
        EXECUTE format(
            'CREATE TRIGGER trg_%1$s_updated_at BEFORE UPDATE ON pay.%1$I
             FOR EACH ROW EXECUTE FUNCTION pay.set_updated_at()', t.table_name);
    END LOOP;
END $$;

-- The exception work queue, with SLA state.
CREATE VIEW pay.v_exception_queue AS
SELECT e.id              AS exception_id,
       e.company_id,
       e.exception_type,
       e.severity,
       e.status,
       e.summary,
       e.assigned_role,
       e.assigned_user_id,
       e.sla_due_at,
       CASE WHEN e.sla_due_at IS NULL THEN 'no_sla'
            WHEN e.sla_due_at < now() THEN 'overdue'
            WHEN e.sla_due_at < now() + interval '4 hours' THEN 'due_soon'
            ELSE 'on_track' END AS sla_state,
       i.id              AS invoice_id,
       i.invoice_no,
       i.invoice_date,
       i.grand_total,
       v.name            AS vendor_name,
       e.created_at
FROM pay.invoice_exception e
JOIN pay.invoice i     ON i.id = e.invoice_id
LEFT JOIN pay.vendor v ON v.id = i.vendor_id
WHERE e.status IN ('open', 'in_progress', 'waiting_vendor');

-- Posted invoices whose input tax credit is not yet safe.
CREATE VIEW pay.v_itc_at_risk AS
SELECT i.id AS invoice_id,
       i.company_id,
       i.vendor_id,
       v.name AS vendor_name,
       i.vendor_gstin,
       i.invoice_no,
       i.invoice_date,
       i.itc_status,
       (i.cgst_amount + i.sgst_amount + i.igst_amount + i.cess_amount)::pay.money AS itc_amount,
       i.payment_status,
       i.payment_hold
FROM pay.invoice i
LEFT JOIN pay.vendor v ON v.id = i.vendor_id
WHERE i.status = 'posted'
  AND i.itc_status IN ('not_checked', 'mismatch', 'missing_in_2b');
