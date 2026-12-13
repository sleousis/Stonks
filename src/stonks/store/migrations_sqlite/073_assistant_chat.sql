-- Agentic chat for the assistant (design docs/design/assistant-chat.md).
--
-- assistant_conversations  pins, archive, soft delete, the active branch
--                          leaf, per-chat switches and the event sequence.
-- assistant_messages       a tree: every message has a parent. Rebuilt
--                          (SQLite cannot change a CHECK) to allow system
--                          notes; old chats become one linear branch.
-- assistant_messages_fts   message search (FTS5, kept by triggers).
-- assistant_turns          outcome, error code and the turn metrics. At most
--                          one running turn per person.
-- assistant_events         the per-chat event log the stream replays
--                          (Last-Event-ID); swept after the reattach window.
-- assistant_queue          messages waiting for a turn, keyed by the
--                          client's message id.
-- assistant_interrupts     confirm cards and questions waiting for a person.
-- assistant_skills(+_versions)  user skills with every saved version.
-- assistant_attachments    uploaded files (stored under the data dir).
-- assistant_summaries      a summary of a branch's oldest turns.
-- assistant_prefs          custom instructions and chat settings per person.
-- assistant_tool_audit     one append-only row per tool call; survives purges.
-- assistant_cases          answers shared for review (frozen copies).
-- assistant_purges         chats purged after Recently deleted.
-- assistant_admin_acceptances  remote model hosts an admin accepted.
-- assistant_model_stats    the token estimate's calibration per model.
-- assistant_tool_results   full tool results (the model saw a short one).
-- order_drafts             rebuilt: withdrawn, voided and needs_recheck
--                          states, currency and FX fields, chat links.
--
-- one-way: old chats become a tree (parents, an active leaf), which an older
--          release does not write, and turns a crash left running are closed.

-- ---- conversations -------------------------------------------------------------
ALTER TABLE assistant_conversations ADD COLUMN active_leaf_id INTEGER;
ALTER TABLE assistant_conversations ADD COLUMN title_source TEXT NOT NULL DEFAULT 'auto'
    CHECK (title_source IN ('auto', 'user', 'fallback'));
ALTER TABLE assistant_conversations ADD COLUMN skill_id TEXT;
ALTER TABLE assistant_conversations ADD COLUMN portfolio_id TEXT;
ALTER TABLE assistant_conversations ADD COLUMN thinking INTEGER NOT NULL DEFAULT 0
    CHECK (thinking IN (0, 1));
ALTER TABLE assistant_conversations ADD COLUMN ask_before_change INTEGER NOT NULL DEFAULT 0
    CHECK (ask_before_change IN (0, 1));
ALTER TABLE assistant_conversations ADD COLUMN model TEXT;
ALTER TABLE assistant_conversations ADD COLUMN pinned_at TEXT;
ALTER TABLE assistant_conversations ADD COLUMN archived_at TEXT;
ALTER TABLE assistant_conversations ADD COLUMN deleted_at TEXT;
ALTER TABLE assistant_conversations ADD COLUMN purge_after TEXT;
ALTER TABLE assistant_conversations ADD COLUMN last_seq INTEGER NOT NULL DEFAULT 0;
ALTER TABLE assistant_conversations ADD COLUMN seen_seq INTEGER NOT NULL DEFAULT 0;
ALTER TABLE assistant_conversations ADD COLUMN source_conversation_id TEXT;
ALTER TABLE assistant_conversations ADD COLUMN source_message_id INTEGER;
ALTER TABLE assistant_conversations ADD COLUMN queue_hold TEXT;
CREATE INDEX IF NOT EXISTS idx_assistant_conversations_list
    ON assistant_conversations(owner_id, deleted_at, archived_at, pinned_at, updated_at);

-- ---- messages: a tree ----------------------------------------------------------------
CREATE TABLE assistant_messages_new (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id   TEXT NOT NULL REFERENCES assistant_conversations(id) ON DELETE CASCADE,
    parent_id         INTEGER,
    role              TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool', 'system')),
    content           TEXT NOT NULL DEFAULT '',
    tool_calls_json   TEXT,
    tool_call_id      TEXT,
    tool_name         TEXT,
    turn_id           TEXT,
    client_message_id TEXT,
    status            TEXT NOT NULL DEFAULT 'complete'
                      CHECK (status IN ('complete', 'streaming', 'stopped', 'failed',
                                        'interrupted', 'cut_off', 'system')),
    reasoning         TEXT,                          -- never sent back to the model
    reasoning_ms      INTEGER,
    attachments_json  TEXT NOT NULL DEFAULT '[]',
    context_refs_json TEXT NOT NULL DEFAULT '[]',
    meta_json         TEXT NOT NULL DEFAULT '{}',    -- grounding, outcome, notices, widgets
    feedback          TEXT CHECK (feedback IN ('up', 'down')),
    feedback_note     TEXT,
    created_at        TEXT NOT NULL
);

-- Old chats are one linear branch: each message's parent is the one before.
INSERT INTO assistant_messages_new (id, conversation_id, parent_id, role, content,
    tool_calls_json, tool_call_id, tool_name, created_at)
SELECT m.id, m.conversation_id,
       (SELECT MAX(p.id) FROM assistant_messages p
         WHERE p.conversation_id = m.conversation_id AND p.id < m.id),
       m.role, m.content, m.tool_calls_json, m.tool_call_id, m.tool_name, m.created_at
  FROM assistant_messages m;

DROP TABLE assistant_messages;
ALTER TABLE assistant_messages_new RENAME TO assistant_messages;

CREATE INDEX IF NOT EXISTS idx_assistant_messages_conversation
    ON assistant_messages(conversation_id, id);
CREATE INDEX IF NOT EXISTS idx_assistant_messages_parent
    ON assistant_messages(conversation_id, parent_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_assistant_messages_client
    ON assistant_messages(conversation_id, client_message_id)
    WHERE client_message_id IS NOT NULL;

UPDATE assistant_conversations
   SET active_leaf_id = (SELECT MAX(id) FROM assistant_messages m
                          WHERE m.conversation_id = assistant_conversations.id);

-- Message search over user and assistant text.
CREATE VIRTUAL TABLE IF NOT EXISTS assistant_messages_fts USING fts5(
    content, content='assistant_messages', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS assistant_messages_fts_ai AFTER INSERT ON assistant_messages BEGIN
    INSERT INTO assistant_messages_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS assistant_messages_fts_ad AFTER DELETE ON assistant_messages BEGIN
    INSERT INTO assistant_messages_fts(assistant_messages_fts, rowid, content)
        VALUES ('delete', old.id, old.content);
END;
CREATE TRIGGER IF NOT EXISTS assistant_messages_fts_au AFTER UPDATE OF content ON assistant_messages BEGIN
    INSERT INTO assistant_messages_fts(assistant_messages_fts, rowid, content)
        VALUES ('delete', old.id, old.content);
    INSERT INTO assistant_messages_fts(rowid, content) VALUES (new.id, new.content);
END;
INSERT INTO assistant_messages_fts(assistant_messages_fts) VALUES ('rebuild');

-- ---- turns ---------------------------------------------------------------------------
ALTER TABLE assistant_turns ADD COLUMN user_message_id INTEGER;
ALTER TABLE assistant_turns ADD COLUMN parent_turn_id TEXT;
ALTER TABLE assistant_turns ADD COLUMN kind TEXT NOT NULL DEFAULT 'message';
ALTER TABLE assistant_turns ADD COLUMN outcome TEXT;
ALTER TABLE assistant_turns ADD COLUMN error_code TEXT;
ALTER TABLE assistant_turns ADD COLUMN error_detail TEXT;
ALTER TABLE assistant_turns ADD COLUMN deadline_at TEXT;
ALTER TABLE assistant_turns ADD COLUMN thinking INTEGER NOT NULL DEFAULT 0;
ALTER TABLE assistant_turns ADD COLUMN model_digest TEXT;
ALTER TABLE assistant_turns ADD COLUMN skill_id TEXT;
ALTER TABLE assistant_turns ADD COLUMN skill_version INTEGER;
ALTER TABLE assistant_turns ADD COLUMN prefs_version INTEGER;
ALTER TABLE assistant_turns ADD COLUMN catalog_version TEXT;
ALTER TABLE assistant_turns ADD COLUMN attachment_hashes_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE assistant_turns ADD COLUMN ttft_ms INTEGER;
ALTER TABLE assistant_turns ADD COLUMN load_ms INTEGER;
ALTER TABLE assistant_turns ADD COLUMN prompt_tokens INTEGER;
ALTER TABLE assistant_turns ADD COLUMN completion_tokens INTEGER;
ALTER TABLE assistant_turns ADD COLUMN tokens_per_second REAL;
ALTER TABLE assistant_turns ADD COLUMN model_calls INTEGER NOT NULL DEFAULT 0;
ALTER TABLE assistant_turns ADD COLUMN tool_ms INTEGER NOT NULL DEFAULT 0;
ALTER TABLE assistant_turns ADD COLUMN flags_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE assistant_turns ADD COLUMN unverified_share REAL;
ALTER TABLE assistant_turns ADD COLUMN claims_flagged INTEGER NOT NULL DEFAULT 0;
ALTER TABLE assistant_turns ADD COLUMN grounding_outcome TEXT;

-- Turns a crash left running can never finish.
UPDATE assistant_turns SET status = 'interrupted', outcome = 'interrupted'
 WHERE status = 'running';
CREATE UNIQUE INDEX IF NOT EXISTS idx_assistant_turns_one_running
    ON assistant_turns(owner_id) WHERE status = 'running';

-- ---- the event log, queue and cards ---------------------------------------------------
CREATE TABLE IF NOT EXISTS assistant_events (
    conversation_id TEXT NOT NULL REFERENCES assistant_conversations(id) ON DELETE CASCADE,
    seq             INTEGER NOT NULL,
    run_id          TEXT,
    type            TEXT NOT NULL,
    payload_json    TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    expires_at      TEXT,
    PRIMARY KEY (conversation_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_assistant_events_expiry ON assistant_events(expires_at);

CREATE TABLE IF NOT EXISTS assistant_queue (
    id                  TEXT PRIMARY KEY,           -- aq_<hex>
    conversation_id     TEXT NOT NULL REFERENCES assistant_conversations(id) ON DELETE CASCADE,
    owner_id            TEXT NOT NULL,
    client_message_id   TEXT NOT NULL,
    text                TEXT NOT NULL DEFAULT '',
    attachment_ids_json TEXT NOT NULL DEFAULT '[]',
    context_refs_json   TEXT NOT NULL DEFAULT '[]',
    parent_id           INTEGER,
    state               TEXT NOT NULL DEFAULT 'queued'
                        CHECK (state IN ('queued', 'starting', 'done', 'returned', 'removed', 'dropped')),
    drop_reason         TEXT,
    created_at          TEXT NOT NULL,
    UNIQUE (owner_id, client_message_id)
);
CREATE INDEX IF NOT EXISTS idx_assistant_queue_owner ON assistant_queue(owner_id, state, created_at);

CREATE TABLE IF NOT EXISTS assistant_interrupts (
    id              TEXT PRIMARY KEY,               -- int_<hex>
    turn_id         TEXT NOT NULL,
    conversation_id TEXT NOT NULL REFERENCES assistant_conversations(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL CHECK (kind IN ('confirm', 'question')),
    tool_call_id    TEXT NOT NULL,
    action_id       TEXT,
    payload_json    TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open', 'answered', 'cancelled', 'expired_released')),
    answer_json     TEXT,
    expires_at      TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    answered_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_assistant_interrupts_conversation
    ON assistant_interrupts(conversation_id, status);

-- ---- skills, attachments, summaries, prefs ---------------------------------------------
CREATE TABLE IF NOT EXISTS assistant_skills (
    id              TEXT PRIMARY KEY,               -- usk_<hex>
    owner_id        TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    current_version INTEGER NOT NULL,
    deleted_at      TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    UNIQUE (owner_id, name)
);
CREATE TABLE IF NOT EXISTS assistant_skill_versions (
    skill_id           TEXT NOT NULL REFERENCES assistant_skills(id) ON DELETE CASCADE,
    version            INTEGER NOT NULL,
    description        TEXT NOT NULL,
    body               TEXT NOT NULL,
    allowed_tools_json TEXT,
    metadata_json      TEXT NOT NULL DEFAULT '{}',
    created_at         TEXT NOT NULL,
    PRIMARY KEY (skill_id, version)
);

CREATE TABLE IF NOT EXISTS assistant_attachments (
    id              TEXT PRIMARY KEY,               -- att_<hex>
    owner_id        TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    conversation_id TEXT,
    kind            TEXT NOT NULL CHECK (kind IN ('text', 'image', 'video')),
    name            TEXT NOT NULL,
    mime            TEXT NOT NULL,
    size_bytes      INTEGER NOT NULL,
    sha256          TEXT NOT NULL,
    rel_path        TEXT NOT NULL,                  -- relative to [assistant.attachments] dir
    model_rel_path  TEXT,
    thumb_rel_path  TEXT,
    width           INTEGER,
    height          INTEGER,
    meta_json       TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assistant_attachments_owner
    ON assistant_attachments(owner_id, created_at);

CREATE TABLE IF NOT EXISTS assistant_summaries (
    conversation_id TEXT NOT NULL REFERENCES assistant_conversations(id) ON DELETE CASCADE,
    leaf_id         INTEGER NOT NULL,
    last_message_id INTEGER NOT NULL,
    text            TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    PRIMARY KEY (conversation_id, leaf_id)
);

CREATE TABLE IF NOT EXISTS assistant_prefs (
    user_id              TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    instructions         TEXT NOT NULL DEFAULT '',
    instructions_version INTEGER NOT NULL DEFAULT 0,
    first_visit_done     INTEGER NOT NULL DEFAULT 0,
    single_key_shortcuts INTEGER NOT NULL DEFAULT 1,
    notify_on_ready      INTEGER NOT NULL DEFAULT 0,
    retention_days       INTEGER,
    time_zone            TEXT,
    updated_at           TEXT NOT NULL
);

-- ---- audit, review cases, purges ------------------------------------------------------
-- One row per tool call, read or write. Append-only and with no foreign
-- key, so it outlives a purged chat.
CREATE TABLE IF NOT EXISTS assistant_tool_audit (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id          TEXT NOT NULL,
    conversation_id  TEXT,
    turn_id          TEXT,
    tool_call_id     TEXT,
    tool             TEXT NOT NULL,
    arguments_sha256 TEXT NOT NULL,
    status           TEXT NOT NULL,
    duration_ms      INTEGER NOT NULL,
    write            INTEGER NOT NULL DEFAULT 0,
    across_users     INTEGER NOT NULL DEFAULT 0,
    change_summary   TEXT,
    created_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assistant_tool_audit_turn ON assistant_tool_audit(turn_id);
CREATE TRIGGER IF NOT EXISTS assistant_tool_audit_no_update BEFORE UPDATE ON assistant_tool_audit
BEGIN SELECT RAISE(ABORT, 'assistant_tool_audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS assistant_tool_audit_no_delete BEFORE DELETE ON assistant_tool_audit
BEGIN SELECT RAISE(ABORT, 'assistant_tool_audit is append-only'); END;

CREATE TABLE IF NOT EXISTS assistant_cases (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    message_id  INTEGER,
    frozen_json TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'new'
                CHECK (status IN ('new', 'stripped', 'promoted', 'dismissed')),
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assistant_purges (
    conversation_id TEXT PRIMARY KEY,
    owner_id        TEXT NOT NULL,
    purged_at       TEXT NOT NULL,
    counts_json     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assistant_admin_acceptances (
    host        TEXT PRIMARY KEY,
    accepted_by TEXT NOT NULL,
    accepted_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assistant_model_stats (
    model       TEXT PRIMARY KEY,
    token_ratio REAL NOT NULL,
    samples     INTEGER NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assistant_tool_results (
    tool_call_id    TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES assistant_conversations(id) ON DELETE CASCADE,
    full_json       TEXT NOT NULL,
    shown_chars     INTEGER NOT NULL,
    total_chars     INTEGER NOT NULL,
    created_at      TEXT NOT NULL
);

-- ---- order drafts: new states and chat links ---------------------------------------------
CREATE TABLE order_drafts_new (
    id                  TEXT PRIMARY KEY,
    owner_id            TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    portfolio_id        TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    source              TEXT NOT NULL CHECK (source IN ('assistant', 'console', 'mcp')),
    conversation_id     TEXT,
    retry_key           TEXT NOT NULL,
    ticker              TEXT NOT NULL,
    side                TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    quantity            REAL NOT NULL CHECK (quantity > 0),
    order_type          TEXT NOT NULL CHECK (order_type IN ('market', 'limit')),
    limit_price         REAL,
    reason              TEXT NOT NULL,
    reference_price     REAL NOT NULL,
    notional            REAL NOT NULL,
    status              TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'placed', 'rejected', 'expired', 'cancelled',
                                          'withdrawn', 'voided', 'needs_recheck')),
    client_id           TEXT,
    created_at          TEXT NOT NULL,
    expires_at          TEXT NOT NULL,
    decided_at          TEXT,
    decided_by          TEXT,
    decision_note       TEXT,
    turn_id             TEXT,
    message_id          INTEGER,
    user_message_id     INTEGER,
    replaced_by_turn_id TEXT,
    void_reason         TEXT,
    instrument_currency TEXT,
    base_currency       TEXT,
    cap_currency        TEXT,
    fx_rate             REAL,
    fx_rate_date        TEXT,
    converted_notional  REAL,
    first_execution_at  TEXT,
    extended_hours      INTEGER NOT NULL DEFAULT 0,
    halt_status         TEXT,
    session_note        TEXT,
    UNIQUE (owner_id, retry_key)
);
INSERT INTO order_drafts_new (id, owner_id, portfolio_id, source, conversation_id, retry_key,
    ticker, side, quantity, order_type, limit_price, reason, reference_price, notional, status,
    client_id, created_at, expires_at, decided_at, decided_by, decision_note)
SELECT id, owner_id, portfolio_id, source, conversation_id, retry_key, ticker, side, quantity,
       order_type, limit_price, reason, reference_price, notional, status, client_id,
       created_at, expires_at, decided_at, decided_by, decision_note
  FROM order_drafts;
DROP TABLE order_drafts;
ALTER TABLE order_drafts_new RENAME TO order_drafts;
CREATE INDEX IF NOT EXISTS idx_order_drafts_owner ON order_drafts(owner_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_order_drafts_conversation ON order_drafts(conversation_id, turn_id);
