-- Revision history of a Studio draft (REQ-STRAT-STUDIO-18).
--
-- Every create, edit, rename, restore and duplicate keeps the draft's
-- content as one row: its name, its rules (or code), its blocks and their
-- layout (migration 124), and what changed.
-- Edits by the same person within 10 minutes join the newest edit row, so
-- the console's autosave does not fill the table. Restoring a revision
-- copies it into the draft as a new row, so a restore never loses anything.
-- Rows go with their draft.

CREATE TABLE IF NOT EXISTS draft_revisions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id      TEXT NOT NULL REFERENCES strategy_drafts(id) ON DELETE CASCADE,
    number        INTEGER NOT NULL,
    change        TEXT NOT NULL
                  CHECK (change IN ('created', 'edited', 'renamed', 'restored', 'duplicated')),
    name          TEXT NOT NULL,
    spec_json     TEXT NOT NULL DEFAULT '{}',
    source_code   TEXT,
    flow_json     TEXT,
    view_json     TEXT,
    restored_from INTEGER,
    actor         TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    UNIQUE (draft_id, number)
);

CREATE INDEX IF NOT EXISTS idx_draft_revisions_draft ON draft_revisions(draft_id, number);

-- Drafts from before this migration start their history as they are now.
INSERT INTO draft_revisions
    (draft_id, number, change, name, spec_json, source_code, flow_json, view_json,
     actor, created_at, updated_at)
SELECT id, 1, 'created', name, spec_json, source_code, flow_json, view_json,
       CASE WHEN owner_id IS NULL THEN NULL ELSE 'user:' || owner_id END,
       updated_at, updated_at
  FROM strategy_drafts
 WHERE id NOT IN (SELECT draft_id FROM draft_revisions);
