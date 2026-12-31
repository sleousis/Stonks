-- The assistant edits strategies, and a copy goes to another member
-- (REQ-FLOW-AI-1, -2, -5, -7, REQ-FLOW-SHARE-2).

-- A change the assistant suggested. Nothing in the strategy changes until its
-- owner accepts it. draft_id is null for a new idea, which becomes a draft
-- when it is accepted. A suggestion that names something no block can do
-- holds no edits.
CREATE TABLE IF NOT EXISTS flow_proposals (
    id           TEXT PRIMARY KEY,
    owner_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    draft_id     TEXT REFERENCES strategy_drafts(id) ON DELETE CASCADE,
    revision     TEXT,
    name         TEXT NOT NULL,
    said_back    TEXT NOT NULL,
    before_json  TEXT NOT NULL,
    edits_json   TEXT NOT NULL,
    chosen_json  TEXT NOT NULL DEFAULT '[]',
    missing_json TEXT NOT NULL DEFAULT '[]',
    status       TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'accepted', 'rejected', 'replaced')),
    created_at   TEXT NOT NULL,
    decided_at   TEXT,
    result_draft TEXT
);

CREATE INDEX IF NOT EXISTS idx_flow_proposals_owner
    ON flow_proposals(owner_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_flow_proposals_draft ON flow_proposals(draft_id, status);

-- Whose words a draft holds: 'file' came from a strategy file, 'member' from
-- another person here. Its texts then reach the assistant as outside text. A
-- copy of such a draft keeps the mark. Null: made here by its owner, or from
-- before this was kept.
ALTER TABLE strategy_drafts ADD COLUMN came_from TEXT CHECK (came_from IN ('file', 'member'));

-- A copy on its way to another member: the strategy and its past as they were
-- when it was sent. The link works once and for a few days. Only a hash of
-- it is kept, and the sender is never told whether anybody opened it.
CREATE TABLE IF NOT EXISTS flow_copies (
    id                 TEXT PRIMARY KEY,
    token_sha256       TEXT NOT NULL UNIQUE,
    sender_id          TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    draft_id           TEXT NOT NULL,
    document_json      TEXT NOT NULL,
    private_lists_json TEXT NOT NULL DEFAULT '[]',
    n_checks           INTEGER NOT NULL,
    checks_unknown     INTEGER NOT NULL DEFAULT 0,
    practice_end       TEXT,
    seen_until         TEXT,
    lockbox_opened_at  TEXT,
    created_at         TEXT NOT NULL,
    expires_at         TEXT NOT NULL,
    taken_at           TEXT
);

CREATE INDEX IF NOT EXISTS idx_flow_copies_sender ON flow_copies(sender_id, draft_id);
