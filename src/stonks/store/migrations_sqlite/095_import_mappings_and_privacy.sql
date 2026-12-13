-- Saved column mappings, safe undo of an import, and hidden amounts in
-- notifications (REQ-BOOKS-IMP-11, REQ-BOOKS-IMP-16, REQ-BOOKS-INT-5).
--
-- statement_mappings holds a person's named column mappings. headers_json
-- is the header row of the file the mapping was saved from, so the next
-- file with the same headers (the same broker's export) is read with it.
--
-- statement_import_duplicates says which earlier import held the rows a
-- later import skipped as duplicates. Undoing the earlier import would take
-- those rows out of the books although the later file had them too, so the
-- undo names that effect and asks first.
--
-- notification_settings.hide_amounts keeps money amounts out of what the
-- channels send (web push, Telegram, email, webhook) for that person.

CREATE TABLE IF NOT EXISTS statement_mappings (
    id           TEXT PRIMARY KEY,                    -- map_<hex>
    user_id      TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name         TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 60),
    headers_json TEXT NOT NULL,                       -- the file's header row, JSON list
    mapping_json TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    last_used_at TEXT,
    UNIQUE (user_id, name)
);

CREATE TABLE IF NOT EXISTS statement_import_duplicates (
    import_id    TEXT NOT NULL REFERENCES statement_imports(id) ON DELETE CASCADE,
    of_import_id TEXT NOT NULL REFERENCES statement_imports(id) ON DELETE CASCADE,
    rows         INTEGER NOT NULL CHECK (rows > 0),
    PRIMARY KEY (import_id, of_import_id)
);

CREATE INDEX IF NOT EXISTS idx_statement_import_duplicates_of
    ON statement_import_duplicates(of_import_id);

ALTER TABLE notification_settings ADD COLUMN hide_amounts INTEGER NOT NULL DEFAULT 0
    CHECK (hide_amounts IN (0, 1));
