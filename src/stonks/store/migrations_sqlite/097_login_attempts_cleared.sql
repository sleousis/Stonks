-- An admin lifts a lock-out (REQ-ACCT-PPL-9).
--
-- The failed tries stay on record. `cleared_at`: the try no longer counts
-- toward the lock of the account. `address_cleared_at`: it no longer counts
-- toward the lock of the address it came from. They are apart so that freeing
-- a shared address never unlocks the other accounts tried from it.
ALTER TABLE login_attempts ADD COLUMN cleared_at TEXT;
ALTER TABLE login_attempts ADD COLUMN address_cleared_at TEXT;

-- Who was refused by a lock, and from which address: a refused try is not a
-- failed one, so it leaves no row in login_attempts. One row per email and
-- address. Rows older than the failure window are pruned on write.
CREATE TABLE IF NOT EXISTS login_refusals (
    email       TEXT NOT NULL,
    ip          TEXT NOT NULL,
    refused_at  TEXT NOT NULL,
    PRIMARY KEY (email, ip)
);
CREATE INDEX IF NOT EXISTS idx_login_refusals_ip ON login_refusals(ip, refused_at);
