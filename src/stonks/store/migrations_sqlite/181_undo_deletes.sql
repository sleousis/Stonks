-- REQ-UX-SAFE-9: what a person just deleted, kept for a short time so Undo
-- can put it back exactly (same id, same history). One row per deleted item,
-- the newest delete wins. rows_json is a JSON list of
-- {"table": ..., "rows": [...]}, parents first. A row past its time is
-- deleted by the next delete and by the retention run.
CREATE TABLE IF NOT EXISTS undo_deletes (
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,
    item_id     TEXT NOT NULL,
    rows_json   TEXT NOT NULL,
    deleted_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    PRIMARY KEY (user_id, kind, item_id)
);

CREATE INDEX IF NOT EXISTS idx_undo_deletes_expires ON undo_deletes(expires_at);
