-- The lifetime cap on wrong second-factor codes (REQ-ACCT-MFA-10) and the
-- short use log of each API token (REQ-API-AUTH-20).

-- Wrong codes in a row since the last right one. At the cap
-- ([auth] max_consecutive_code_failures, 100) mfa_locked_at is set and no
-- code is accepted until an admin resets the second factor.
ALTER TABLE users ADD COLUMN mfa_failures INTEGER NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN mfa_locked_at TEXT;

-- The last 20 uses of each token: when, from which address and which part
-- of the API. Never the path, the query or the token. stonks.auth.token_uses
-- trims the older rows in the same write.
CREATE TABLE IF NOT EXISTS api_token_uses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    token_id    TEXT NOT NULL REFERENCES api_tokens(id),
    user_id     TEXT NOT NULL REFERENCES users(id),
    used_at     TEXT NOT NULL,
    ip          TEXT,
    route_group TEXT NOT NULL                            -- "portfolio" of /api/portfolio/...
);

CREATE INDEX IF NOT EXISTS idx_api_token_uses_token ON api_token_uses(token_id, id);
CREATE INDEX IF NOT EXISTS idx_api_token_uses_user ON api_token_uses(user_id);
