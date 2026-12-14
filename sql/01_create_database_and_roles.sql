-- =====================================================================
-- Smart Payables System - database and roles
--
-- Run ONCE per server as the server admin (local: postgres superuser;
-- Azure: the Flexible Server admin), connected to the "postgres" database.
-- Passwords are passed in, never written in this file:
--
--   psql -h <host> -U <admin> -d postgres ^
--        -v owner_password="..." -v app_password="..." -v readonly_password="..." ^
--        -f sql\01_create_database_and_roles.sql
--
-- Roles
--   pay_owner     owns the schema and every table; used ONLY by Alembic migrations
--   pay_app       used by the API, worker and jobs; read/write data, no DDL
--   pay_readonly  reporting, Power BI and support queries; SELECT only
-- =====================================================================

\set ON_ERROR_STOP on

CREATE ROLE pay_owner    LOGIN PASSWORD :'owner_password';
CREATE ROLE pay_app      LOGIN PASSWORD :'app_password';
CREATE ROLE pay_readonly LOGIN PASSWORD :'readonly_password';

-- On Azure the admin is not a superuser: it must be a member of pay_owner
-- to create a database owned by it (PostgreSQL 16 rule). Harmless locally.
GRANT pay_owner TO CURRENT_USER;

CREATE DATABASE smart_payables
    OWNER pay_owner
    ENCODING 'UTF8'
    TEMPLATE template0;

-- Only our three roles may connect.
REVOKE CONNECT ON DATABASE smart_payables FROM PUBLIC;
GRANT  CONNECT ON DATABASE smart_payables TO pay_owner, pay_app, pay_readonly;

-- Every role finds the "pay" tables without schema prefixes.
ALTER ROLE pay_owner    IN DATABASE smart_payables SET search_path = pay, public;
ALTER ROLE pay_app      IN DATABASE smart_payables SET search_path = pay, public;
ALTER ROLE pay_readonly IN DATABASE smart_payables SET search_path = pay, public;

-- All timestamps are stored as timestamptz (UTC); show them in IST by default.
ALTER DATABASE smart_payables SET timezone = 'Asia/Kolkata';
