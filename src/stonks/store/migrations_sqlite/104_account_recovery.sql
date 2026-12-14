-- Account recovery and confirmed alert addresses (REQ-ACCT-REG-15,
-- REQ-ACCT-REG-18, REQ-NOTIF-MAIL-8).
--
-- 1. account_tokens gains two purposes: `mfa_recovery` (the link that
--    confirms a request to reset a lost second factor) and `alert_email`
--    (the link that confirms an alert address other than the account's).
-- 2. account_emails gains three purposes: `security` (new device, password
--    reset, second factor reset, account deleted), `recovery` and
--    `alert_email`.
-- 3. mfa_recovery_requests: one row per confirmed request to reset a lost
--    second factor. It takes effect at the first sign-in after `due_at`
--    unless the person cancels it from a signed-in session first.
-- 4. notification_settings.alert_email (confirmed) and
--    alert_email_pending (waits for its link).
--
-- SQLite cannot change a CHECK, so the two tables are rebuilt with their
-- rows and ids. Nothing references either of them.
--
-- two-way: the rebuilt tables keep every row and id.

CREATE TABLE account_tokens_104 (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose     TEXT NOT NULL CHECK (purpose IN
                    ('verify_email', 'reset_password', 'mfa_recovery', 'alert_email')),
    token_hash  TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    used_at     TEXT,
    revoked_at  TEXT
);
INSERT INTO account_tokens_104
    SELECT id, user_id, purpose, token_hash, created_at, expires_at, used_at, revoked_at
      FROM account_tokens;
DROP INDEX IF EXISTS idx_account_tokens_user;
DROP TABLE account_tokens;
ALTER TABLE account_tokens_104 RENAME TO account_tokens;
CREATE INDEX IF NOT EXISTS idx_account_tokens_user ON account_tokens(user_id, purpose);

CREATE TABLE account_emails_104 (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id          TEXT REFERENCES users(id) ON DELETE CASCADE,
    purpose          TEXT NOT NULL CHECK (purpose IN
                        ('verify', 'already_registered', 'approved', 'reset', 'security',
                         'recovery', 'alert_email')),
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
INSERT INTO account_emails_104
    SELECT id, user_id, purpose, to_address, subject, body_sealed, status, attempts,
           next_attempt_at, last_error, created_at, sent_at
      FROM account_emails;
DROP INDEX IF EXISTS idx_account_emails_due;
DROP TABLE account_emails;
ALTER TABLE account_emails_104 RENAME TO account_emails;
CREATE INDEX IF NOT EXISTS idx_account_emails_due ON account_emails(status, next_attempt_at);

CREATE TABLE IF NOT EXISTS mfa_recovery_requests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    confirmed_at  TEXT NOT NULL,
    due_at        TEXT NOT NULL,
    cancelled_at  TEXT,
    cancelled_by  TEXT,
    done_at       TEXT
);

CREATE INDEX IF NOT EXISTS idx_mfa_recovery_user ON mfa_recovery_requests(user_id, due_at);

ALTER TABLE notification_settings ADD COLUMN alert_email TEXT;
ALTER TABLE notification_settings ADD COLUMN alert_email_pending TEXT;
