-- A first password set by someone else is changed at the first sign-in
-- (REQ-ACCT-AUTH-12), and an admin can invite a person with a one-time link
-- instead of a password (REQ-UX-HELP-8).
--
-- 1. users.must_change_password: 1 while the person still signs in with the
--    password an admin or the shell typed for them. A sign-in then opens
--    nothing but the change of it.
-- 2. account_tokens gains the purpose `invite`, account_emails too.
--
-- SQLite cannot change a CHECK, so the two tables are rebuilt with their
-- rows and ids. Nothing references either of them.
--
-- two-way: the old version ignores the column and the new purpose.

ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0;

-- People an admin added who never signed in still hold that first password.
UPDATE users SET must_change_password = 1
 WHERE kind = 'human' AND origin = 'admin' AND id <> 'usr_owner'
   AND password_hash IS NOT NULL AND last_login_at IS NULL AND deleted_at IS NULL;

CREATE TABLE account_tokens_122 (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose     TEXT NOT NULL CHECK (purpose IN
                    ('verify_email', 'reset_password', 'mfa_recovery', 'alert_email', 'invite')),
    token_hash  TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    used_at     TEXT,
    revoked_at  TEXT
);
INSERT INTO account_tokens_122
    SELECT id, user_id, purpose, token_hash, created_at, expires_at, used_at, revoked_at
      FROM account_tokens;
DROP INDEX IF EXISTS idx_account_tokens_user;
DROP TABLE account_tokens;
ALTER TABLE account_tokens_122 RENAME TO account_tokens;
CREATE INDEX IF NOT EXISTS idx_account_tokens_user ON account_tokens(user_id, purpose);

CREATE TABLE account_emails_122 (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id          TEXT REFERENCES users(id) ON DELETE CASCADE,
    purpose          TEXT NOT NULL CHECK (purpose IN
                        ('verify', 'already_registered', 'approved', 'reset', 'security',
                         'recovery', 'alert_email', 'invite')),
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
INSERT INTO account_emails_122
    SELECT id, user_id, purpose, to_address, subject, body_sealed, status, attempts,
           next_attempt_at, last_error, created_at, sent_at
      FROM account_emails;
DROP INDEX IF EXISTS idx_account_emails_due;
DROP TABLE account_emails;
ALTER TABLE account_emails_122 RENAME TO account_emails;
CREATE INDEX IF NOT EXISTS idx_account_emails_due ON account_emails(status, next_attempt_at);
