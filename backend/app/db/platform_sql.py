"""SQL for the platform services: company context, users, audit log, jobs, rules.

Plain strings, no imports (tested directly against PostgreSQL). Parameters are :name;
casts are CAST(x AS type). JSON parameters are passed as text and cast to jsonb.
"""

# ------------------------------------------------------------------ company and users

GET_COMPANY = """
SELECT c.id AS company_id, t.id AS tenant_id, c.name AS company_name
FROM pay.company c JOIN pay.tenant t ON t.id = c.tenant_id
WHERE t.code = :tenant_code AND c.name = :company_name
"""

UPSERT_USER = """
INSERT INTO pay.app_user (tenant_id, email, display_name)
VALUES (:tenant_id, :email, :display_name)
ON CONFLICT (tenant_id, email) DO UPDATE SET display_name = EXCLUDED.display_name, is_active = true
RETURNING id
"""

ADD_USER_ROLE = """
INSERT INTO pay.user_company_role (user_id, company_id, role)
VALUES (:user_id, :company_id, :role)
ON CONFLICT DO NOTHING
"""

GET_USER = """
SELECT u.id, u.email, u.display_name,
       COALESCE(array_agg(r.role ORDER BY r.role) FILTER (WHERE r.role IS NOT NULL), '{}') AS roles
FROM pay.app_user u
LEFT JOIN pay.user_company_role r ON r.user_id = u.id AND r.company_id = :company_id
WHERE u.tenant_id = :tenant_id AND u.email = :email AND u.is_active
GROUP BY u.id
"""

LIST_USERS = """
SELECT u.id, u.email, u.display_name,
       COALESCE(array_agg(r.role ORDER BY r.role) FILTER (WHERE r.role IS NOT NULL), '{}') AS roles
FROM pay.app_user u
LEFT JOIN pay.user_company_role r ON r.user_id = u.id AND r.company_id = :company_id
WHERE u.tenant_id = :tenant_id AND u.is_active
GROUP BY u.id
ORDER BY u.display_name
"""

TOUCH_LAST_LOGIN = "UPDATE pay.app_user SET last_login_at = now() WHERE id = :user_id"

# Microsoft Entra sign-in: the user row is created or updated from the token (first sign-in)
FIND_ENTRA_USER = """
SELECT id, is_active FROM pay.app_user
WHERE tenant_id = :tenant_id AND (entra_object_id = CAST(:object_id AS uuid) OR email = :email)
ORDER BY (entra_object_id = CAST(:object_id AS uuid)) DESC NULLS LAST
LIMIT 1
"""

INSERT_ENTRA_USER = """
INSERT INTO pay.app_user (tenant_id, entra_object_id, email, display_name, last_login_at)
VALUES (:tenant_id, CAST(:object_id AS uuid), :email, :display_name, now())
RETURNING id
"""

UPDATE_ENTRA_USER = """
UPDATE pay.app_user
SET entra_object_id = CAST(:object_id AS uuid), email = :email, display_name = :display_name,
    last_login_at = now(), updated_at = now()
WHERE id = :user_id
"""

REMOVE_OTHER_ROLES = """
DELETE FROM pay.user_company_role
WHERE user_id = :user_id AND company_id = :company_id
  AND NOT (role = ANY(CAST(:roles AS text[])))
"""

# ------------------------------------------------------------------ audit log (append-only)

INSERT_AUDIT = """
INSERT INTO pay.audit_log
    (tenant_id, company_id, actor_type, actor_user_id, action, entity_type, entity_id,
     before_data, after_data, request_id)
VALUES (:tenant_id, :company_id, :actor_type, :actor_user_id, :action, :entity_type, :entity_id,
        CAST(:before_data AS jsonb), CAST(:after_data AS jsonb), :request_id)
RETURNING id
"""

LIST_AUDIT = """
SELECT a.id, a.occurred_at, a.actor_type, u.display_name AS actor_name, a.action,
       a.entity_type, a.entity_id, a.before_data, a.after_data, a.request_id
FROM pay.audit_log a
LEFT JOIN pay.app_user u ON u.id = a.actor_user_id
WHERE a.company_id = :company_id
  AND (CAST(:action_prefix AS text) IS NULL OR a.action LIKE CAST(:action_prefix AS text) || '%')
  AND (CAST(:actor_type AS text) IS NULL OR a.actor_type = CAST(:actor_type AS text))
ORDER BY a.id DESC
LIMIT :limit
"""

# ------------------------------------------------------------------ jobs

ENQUEUE_JOB = """
INSERT INTO pay.job (company_id, job_type, payload, run_after, max_attempts, dedupe_key, created_by)
VALUES (:company_id, :job_type, CAST(:payload AS jsonb),
        now() + make_interval(secs => :delay_seconds), :max_attempts, :dedupe_key, :created_by)
ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running')
DO NOTHING
RETURNING id
"""

# Takes the next due job, or one whose worker died (running for over 15 minutes).
CLAIM_JOB = """
UPDATE pay.job
SET status = 'running', attempts = attempts + 1, locked_by = :worker_id, locked_at = now(),
    started_at = now(), finished_at = NULL
WHERE id = (
    SELECT id FROM pay.job
    WHERE (status = 'queued' AND run_after <= now())
       OR (status = 'running' AND locked_at < now() - interval '15 minutes')
    ORDER BY run_after, created_at
    LIMIT 1
    FOR UPDATE SKIP LOCKED
)
RETURNING id, company_id, job_type, payload, attempts, max_attempts, created_by
"""

MARK_JOB_SUCCEEDED = """
UPDATE pay.job
SET status = 'succeeded', result = CAST(:result AS jsonb), last_error = NULL,
    finished_at = now(), locked_by = NULL
WHERE id = :job_id
"""

MARK_JOB_RETRY = """
UPDATE pay.job
SET status = 'queued', run_after = now() + make_interval(secs => :delay_seconds),
    last_error = :error, locked_by = NULL
WHERE id = :job_id
"""

MARK_JOB_FAILED = """
UPDATE pay.job
SET status = 'failed', last_error = :error, finished_at = now(), locked_by = NULL
WHERE id = :job_id
"""

RETRY_FAILED_JOB = """
UPDATE pay.job
SET status = 'queued', run_after = now(), attempts = 0, finished_at = NULL
WHERE id = :job_id AND status = 'failed'
RETURNING id, job_type
"""

LIST_JOBS = """
SELECT id, job_type, status, attempts, max_attempts, run_after, created_at, started_at,
       finished_at, last_error, result, payload
FROM pay.job
WHERE company_id = :company_id OR company_id IS NULL
ORDER BY created_at DESC
LIMIT :limit
"""

UPSERT_SCHEDULE = """
INSERT INTO pay.job_schedule (name, job_type, payload, interval_seconds)
VALUES (:name, :job_type, CAST(:payload AS jsonb), :interval_seconds)
ON CONFLICT (name) DO UPDATE SET
    job_type         = EXCLUDED.job_type,
    payload          = EXCLUDED.payload,
    interval_seconds = EXCLUDED.interval_seconds,
    enabled          = true
"""

DUE_SCHEDULES = """
SELECT name, job_type, payload, interval_seconds
FROM pay.job_schedule
WHERE enabled AND next_run_at <= now()
FOR UPDATE SKIP LOCKED
"""

ADVANCE_SCHEDULE = """
UPDATE pay.job_schedule
SET last_run_at = now(), next_run_at = now() + make_interval(secs => :interval_seconds)
WHERE name = :name
"""

GET_SCHEDULE = """
SELECT name, job_type, payload FROM pay.job_schedule WHERE name = :name
"""

LIST_SCHEDULES = """
SELECT name, job_type, interval_seconds, enabled, next_run_at, last_run_at
FROM pay.job_schedule
ORDER BY name
"""

# ------------------------------------------------------------------ rules (GoRules ZEN decisions)

# A system default (company_id NULL) is added only if none is published yet for that rule.
SEED_DEFAULT_RULE = """
INSERT INTO pay.rule_set (company_id, rule_key, version, content, status, notes, published_at)
SELECT NULL, CAST(:rule_key AS text), :version, CAST(:content AS jsonb), 'published', :notes, now()
WHERE NOT EXISTS (
    SELECT 1 FROM pay.rule_set
    WHERE company_id IS NULL AND rule_key = CAST(:rule_key AS text) AND status = 'published'
)
"""

# A changed template (rule_templates/*.json) becomes the next system default version; the old
# one is retired. Nothing happens if the content is the same.
UPGRADE_DEFAULT_RULE = """
WITH current_default AS (
    SELECT id, version, content FROM pay.rule_set
    WHERE company_id IS NULL AND rule_key = CAST(:rule_key AS text) AND status = 'published'
    ORDER BY version DESC LIMIT 1
), retired AS (
    UPDATE pay.rule_set SET status = 'retired'
    WHERE id IN (SELECT id FROM current_default WHERE content <> CAST(:content AS jsonb))
    RETURNING version
)
INSERT INTO pay.rule_set (company_id, rule_key, version, content, status, notes, published_at)
SELECT NULL, CAST(:rule_key AS text), version + 1, CAST(:content AS jsonb), 'published',
       :notes, now()
FROM retired
"""

# The company's own published version wins over the system default.
GET_PUBLISHED_RULE = """
SELECT id, company_id, rule_key, version, content, published_at
FROM pay.rule_set
WHERE rule_key = :rule_key AND status = 'published'
  AND (company_id = :company_id OR company_id IS NULL)
ORDER BY company_id NULLS LAST, version DESC
LIMIT 1
"""

LIST_PUBLISHED_RULES = """
SELECT DISTINCT ON (rule_key) id, company_id, rule_key, version, content, published_at
FROM pay.rule_set
WHERE status = 'published' AND (company_id = :company_id OR company_id IS NULL)
ORDER BY rule_key, company_id NULLS LAST, version DESC
"""
