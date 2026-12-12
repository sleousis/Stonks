-- The SHA-256 of an imported statement file (REQ-BOOKS-IMP-15). The file
-- itself is never stored: only the parsed rows and this hash, so the same
-- file can be recognised without keeping it. NULL for imports made before.
ALTER TABLE statement_imports ADD COLUMN content_sha256 TEXT
    CHECK (content_sha256 IS NULL OR length(content_sha256) = 64);
