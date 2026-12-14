-- =====================================================================
-- Smart Payables System - privileges
-- Run as pay_owner, connected to smart_payables, after 02_schema.sql.
-- The DEFAULT PRIVILEGES part means tables added later by Alembic
-- (which also runs as pay_owner) get the same grants automatically.
-- =====================================================================

\set ON_ERROR_STOP on

-- Nobody else may create objects in our schema.
REVOKE ALL ON SCHEMA pay FROM PUBLIC;
GRANT USAGE ON SCHEMA pay TO pay_app, pay_readonly;

-- ---- pay_app: read/write data, no DDL ----
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA pay TO pay_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA pay TO pay_app;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA pay TO pay_app;

-- audit_log is append-only for the app.
REVOKE UPDATE, DELETE, TRUNCATE ON pay.audit_log FROM pay_app;

-- Reference data is maintained by migrations / admin scripts, not the app.
REVOKE INSERT, UPDATE, DELETE ON pay.gst_state, pay.hsn_sac, pay.hsn_sac_rate FROM pay_app;

-- ---- pay_readonly: SELECT only ----
GRANT SELECT ON ALL TABLES IN SCHEMA pay TO pay_readonly;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA pay TO pay_readonly;

-- ---- future objects created by pay_owner ----
ALTER DEFAULT PRIVILEGES FOR ROLE pay_owner IN SCHEMA pay
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO pay_app;
ALTER DEFAULT PRIVILEGES FOR ROLE pay_owner IN SCHEMA pay
    GRANT USAGE, SELECT ON SEQUENCES TO pay_app;
ALTER DEFAULT PRIVILEGES FOR ROLE pay_owner IN SCHEMA pay
    GRANT EXECUTE ON FUNCTIONS TO pay_app, pay_readonly;
ALTER DEFAULT PRIVILEGES FOR ROLE pay_owner IN SCHEMA pay
    GRANT SELECT ON TABLES TO pay_readonly;
