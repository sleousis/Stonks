-- An admin lifts a lock-out (REQ-ACCT-PPL-9).
--
-- The failed tries stay on record. A cleared one no longer counts toward
-- the lock, for the account and for the address it came from.
ALTER TABLE login_attempts ADD COLUMN cleared_at TEXT;
