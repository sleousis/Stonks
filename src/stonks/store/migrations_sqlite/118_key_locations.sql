-- Where the keys are kept (REQ-OPS-ABS-4).
--
-- One row per key: the place it is kept and who else can reach it, in words,
-- never the key itself. A confirmation rewrites the row, so old words do not
-- stay behind. audit_log keeps who confirmed and when.

CREATE TABLE IF NOT EXISTS key_locations (
    key          TEXT PRIMARY KEY
                 CHECK (key IN ('backup_keys', 'secret_keys', 'bucket_access')),
    place        TEXT NOT NULL,
    who_else     TEXT NOT NULL,
    confirmed_by TEXT NOT NULL,
    confirmed_at TEXT NOT NULL                       -- ISO-8601 UTC
);
