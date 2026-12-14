-- The credential behind each audited action, and no way to replace a row
-- (REQ-API-AUTH-15, REQ-QUAL-SEC-19).
--
-- credential_kind: session, token, legacy (the shared token), assistant,
--   telegram or cli. NULL for rows before this migration, for the
--   scheduler and for work a background job does later.
-- credential_id: the token id, or the start of the session's stored hash.
--   Never a secret.
--
-- Migration 010 already refuses UPDATE and DELETE on audit_log. INSERT OR
-- REPLACE removes the old row without firing a delete trigger (SQLite runs
-- those only with recursive_triggers on), so a third trigger refuses an
-- insert over an existing id.

ALTER TABLE audit_log ADD COLUMN credential_kind TEXT;
ALTER TABLE audit_log ADD COLUMN credential_id TEXT;

CREATE INDEX IF NOT EXISTS idx_audit_log_credential
    ON audit_log(credential_kind, credential_id, id);

CREATE TRIGGER IF NOT EXISTS audit_log_no_replace
BEFORE INSERT ON audit_log
WHEN NEW.id IS NOT NULL AND EXISTS (SELECT 1 FROM audit_log WHERE id = NEW.id)
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;
