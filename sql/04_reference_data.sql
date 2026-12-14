-- =====================================================================
-- Smart Payables System - reference data
-- Run as pay_owner, connected to smart_payables. Safe to run again.
--
-- GST state codes (first two digits of every GSTIN).
-- HSN/SAC codes and rates are NOT seeded here: load them from an
-- authoritative source with effective dates (rates changed in Sept 2025).
-- =====================================================================

\set ON_ERROR_STOP on

INSERT INTO pay.gst_state (code, name, is_active) VALUES
    ('01', 'Jammu and Kashmir', true),
    ('02', 'Himachal Pradesh', true),
    ('03', 'Punjab', true),
    ('04', 'Chandigarh', true),
    ('05', 'Uttarakhand', true),
    ('06', 'Haryana', true),
    ('07', 'Delhi', true),
    ('08', 'Rajasthan', true),
    ('09', 'Uttar Pradesh', true),
    ('10', 'Bihar', true),
    ('11', 'Sikkim', true),
    ('12', 'Arunachal Pradesh', true),
    ('13', 'Nagaland', true),
    ('14', 'Manipur', true),
    ('15', 'Mizoram', true),
    ('16', 'Tripura', true),
    ('17', 'Meghalaya', true),
    ('18', 'Assam', true),
    ('19', 'West Bengal', true),
    ('20', 'Jharkhand', true),
    ('21', 'Odisha', true),
    ('22', 'Chhattisgarh', true),
    ('23', 'Madhya Pradesh', true),
    ('24', 'Gujarat', true),
    ('25', 'Daman and Diu (merged into 26)', false),
    ('26', 'Dadra and Nagar Haveli and Daman and Diu', true),
    ('27', 'Maharashtra', true),
    ('28', 'Andhra Pradesh (before 2014)', false),
    ('29', 'Karnataka', true),
    ('30', 'Goa', true),
    ('31', 'Lakshadweep', true),
    ('32', 'Kerala', true),
    ('33', 'Tamil Nadu', true),
    ('34', 'Puducherry', true),
    ('35', 'Andaman and Nicobar Islands', true),
    ('36', 'Telangana', true),
    ('37', 'Andhra Pradesh', true),
    ('38', 'Ladakh', true),
    ('97', 'Other Territory', true),
    ('99', 'Centre Jurisdiction', true)
ON CONFLICT (code) DO UPDATE
    SET name = EXCLUDED.name, is_active = EXCLUDED.is_active;
