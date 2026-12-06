-- Open sign-up (docs/design/open-signup.md, section 8.2).
--
-- `users` gains the account states as new columns, because `status` has a
-- CHECK (active, disabled) and changing it means rebuilding a table many
-- others reference. `sign_in_gate` (stonks.signup.gate) is the one reader.
--
--   origin               'admin' (an admin or the shell made it) or 'self'
--   email_verified_at    when the person confirmed the email link
--   approval             NULL (none needed), 'pending' or 'approved'
--   approval_reason      why it waits: 'mode' (approval mode, after the
--                        email), 'cap' (the daily cap; the email must still
--                        be confirmed) or 'no_email' (the server couldn't
--                        send one, so the admin's approval stands in for it)
--   approved_by/at       the admin and the time
--   deleted_at           set by erasure; the row then has no email or secrets
--   quota_overrides_json per-user quota overrides an admin set

ALTER TABLE users ADD COLUMN origin TEXT NOT NULL DEFAULT 'admin'
    CHECK (origin IN ('admin', 'self'));
ALTER TABLE users ADD COLUMN email_verified_at TEXT;
ALTER TABLE users ADD COLUMN approval TEXT
    CHECK (approval IS NULL OR approval IN ('pending', 'approved'));
ALTER TABLE users ADD COLUMN approval_reason TEXT
    CHECK (approval_reason IS NULL OR approval_reason IN ('mode', 'cap', 'no_email'));
ALTER TABLE users ADD COLUMN approved_by TEXT;
ALTER TABLE users ADD COLUMN approved_at TEXT;
ALTER TABLE users ADD COLUMN deleted_at TEXT;
ALTER TABLE users ADD COLUMN quota_overrides_json TEXT NOT NULL DEFAULT '{}';

CREATE INDEX IF NOT EXISTS idx_users_signups ON users(origin, approval, created_at);

-- Single-use links for email confirmation and password reset. Only the
-- SHA-256 of the 32-byte token is stored. Issuing a token revokes the
-- user's older live tokens of the same purpose (newest link only).
CREATE TABLE IF NOT EXISTS account_tokens (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose     TEXT NOT NULL CHECK (purpose IN ('verify_email', 'reset_password')),
    token_hash  TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    used_at     TEXT,
    revoked_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_account_tokens_user ON account_tokens(user_id, purpose);

-- Acceptance of the terms, privacy notice and risk notice. Append only
-- like audit_log: the rows prove what a (later pseudonymous) id accepted.
-- No foreign key, like audit_log: a purged pending account leaves its
-- acceptance rows behind under an id that no longer names anyone.
CREATE TABLE IF NOT EXISTS consents (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('terms', 'privacy', 'risk')),
    version      INTEGER NOT NULL CHECK (version >= 1),
    accepted_at  TEXT NOT NULL,
    ip           TEXT
);

CREATE INDEX IF NOT EXISTS idx_consents_user ON consents(user_id, kind, version);

CREATE TRIGGER IF NOT EXISTS consents_no_update
BEFORE UPDATE ON consents
BEGIN
    SELECT RAISE(ABORT, 'consents is append-only');
END;

CREATE TRIGGER IF NOT EXISTS consents_no_delete
BEFORE DELETE ON consents
BEGIN
    SELECT RAISE(ABORT, 'consents is append-only');
END;

-- Rate limit counters for sign-up, account emails and reset requests.
-- `email_hash` is the SHA-256 of the normalized address, so the table holds
-- no address. Pruned after 30 days by the account_cleanup job.
CREATE TABLE IF NOT EXISTS signup_attempts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL CHECK (kind IN ('signup', 'email_send', 'reset_request')),
    email_hash  TEXT,
    ip          TEXT,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_signup_attempts_ip ON signup_attempts(kind, ip, created_at);
CREATE INDEX IF NOT EXISTS idx_signup_attempts_email
    ON signup_attempts(kind, email_hash, created_at);

-- Per-day use that no other table counts (vendor credits, assistant
-- messages). Days are UTC dates (YYYY-MM-DD).
CREATE TABLE IF NOT EXISTS usage_counters (
    user_id  TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind     TEXT NOT NULL,
    day      TEXT NOT NULL,
    used     INTEGER NOT NULL DEFAULT 0 CHECK (used >= 0),
    PRIMARY KEY (user_id, kind, day)
);

-- Self-service data exports. `path` is relative to the data directory.
CREATE TABLE IF NOT EXISTS account_exports (
    id             TEXT PRIMARY KEY,                -- exp_<hex>
    user_id        TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    job_id         TEXT,
    status         TEXT NOT NULL CHECK (status IN ('queued', 'ready', 'failed', 'expired')),
    path           TEXT,
    error          TEXT,
    created_at     TEXT NOT NULL,
    expires_at     TEXT NOT NULL,
    downloaded_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_account_exports_user ON account_exports(user_id, created_at);

-- Account emails (confirm, already registered, approved, reset). Their own
-- queue, not notification_outbox: they ignore preferences, quiet hours and
-- dedupe, go to email only, and carry a single-use link that must never
-- reach the in-app feed. The body is sealed with STONKS_SECRET_KEYS and
-- cleared once sent. `to_address` is cleared at the same time.
CREATE TABLE IF NOT EXISTS account_emails (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id          TEXT REFERENCES users(id) ON DELETE CASCADE,
    purpose          TEXT NOT NULL
                     CHECK (purpose IN ('verify', 'already_registered', 'approved', 'reset')),
    to_address       TEXT,
    subject          TEXT NOT NULL,
    body_sealed      TEXT,
    status           TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'sending', 'failed', 'sent', 'dead')),
    attempts         INTEGER NOT NULL DEFAULT 0,
    next_attempt_at  TEXT NOT NULL,
    last_error       TEXT,
    created_at       TEXT NOT NULL,
    sent_at          TEXT
);

CREATE INDEX IF NOT EXISTS idx_account_emails_due ON account_emails(status, next_attempt_at);
