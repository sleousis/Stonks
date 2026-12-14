-- Deleting your own account has seven days in which a sign-in cancels it
-- (REQ-ACCT-REG-9). accounts/deletion.py is the only writer. Both columns
-- are NULL for an account nobody asked to delete, and again once it is
-- erased or the person signed in.
ALTER TABLE users ADD COLUMN deletion_requested_at TEXT;
ALTER TABLE users ADD COLUMN deletion_due_at TEXT;

CREATE INDEX IF NOT EXISTS idx_users_deletion_due
    ON users(deletion_due_at) WHERE deletion_due_at IS NOT NULL;
