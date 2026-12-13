-- API hardening (REQ-API-WRITE-2, REQ-API-JOBS-13, REQ-ACCT-TOK-8).
--
-- one-way: an API token without an end date gets one, and nothing records
--          that it had none.

-- The first answer to a POST that carried an Idempotency-Key, kept for
-- [api] idempotency_hours (24) so a repeat returns it instead of acting
-- twice. Keyed per user: two people may use the same key. `fingerprint`
-- is a hash of the method, path and body; the same key with another body
-- is refused. `status` NULL marks a request still running.
CREATE TABLE IF NOT EXISTS idempotency_keys (
    user_id      TEXT NOT NULL,
    key          TEXT NOT NULL,
    fingerprint  TEXT NOT NULL,
    status       INTEGER,
    content_type TEXT,
    body         BLOB,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (user_id, key)
);
CREATE INDEX IF NOT EXISTS idx_idempotency_keys_created ON idempotency_keys(created_at);

-- Jobs deleted after [api] job_retention_days (30), so their id answers
-- 404 `job_expired` instead of a plain not found.
CREATE TABLE IF NOT EXISTS pruned_jobs (
    id        TEXT PRIMARY KEY,
    pruned_at TEXT NOT NULL
);

-- The day the owner was told a token expires within 7 days, so the daily
-- job tells them once.
ALTER TABLE api_tokens ADD COLUMN expiry_notice_at TEXT;

-- Every token now expires, 365 days after it was made at most
-- (REQ-API-AUTH-9). Tokens made without an expiry get that date.
UPDATE api_tokens
   SET expires_at = strftime('%Y-%m-%dT%H:%M:%S+00:00', created_at, '+365 days')
 WHERE expires_at IS NULL;
