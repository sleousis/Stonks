-- Passkeys and phone biometrics (WebAuthn) as the second factor
-- (REQ-ACCT-MFA-9, REQ-UX-PHONE-11). `auth/service.py` is the only writer.
-- Only public keys are stored: a passkey's private key never leaves the
-- phone or security key. An admin second-factor reset deletes the rows.
CREATE TABLE IF NOT EXISTS passkeys (
    id           TEXT PRIMARY KEY,           -- the credential id, base64url
    user_id      TEXT NOT NULL REFERENCES users(id),
    rp_id        TEXT NOT NULL,              -- the site name the passkey belongs to
    name         TEXT NOT NULL,
    public_key   BLOB NOT NULL,              -- COSE public key
    sign_count   INTEGER NOT NULL DEFAULT 0,
    transports   TEXT,                       -- JSON list, a hint for the browser
    aaguid       TEXT,
    backed_up    INTEGER NOT NULL DEFAULT 0, -- synced passkey (phone or password manager)
    created_at   TEXT NOT NULL,
    last_used_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_passkeys_user ON passkeys (user_id);

-- One live ceremony per session; spent on the first answer, right or wrong.
CREATE TABLE IF NOT EXISTS passkey_challenges (
    session_hash TEXT PRIMARY KEY,
    purpose      TEXT NOT NULL CHECK (purpose IN ('register', 'verify')),
    challenge    TEXT NOT NULL,
    expires_at   TEXT NOT NULL
);
