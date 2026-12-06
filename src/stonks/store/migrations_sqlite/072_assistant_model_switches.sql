-- Model switching and thinking for the assistant chat
-- (docs/operations.md, docs/requirements/assistant-chat.md sections 23 and 24).
--
-- One model fits the GPU at a time, so a chat that picks another model
-- makes the server unload one and load the other. Each switch is a row
-- here with the time of each phase, so a chat can follow it by id after a
-- reconnect, the load estimate is the median of real loads, and the admin
-- page counts failures (CHAT-MODEL-2, -4, -23, -33, -36).
--
--   reason       pick (a person chose it), turn (a message needed it), warm
--                (opening a chat), fallback (the slot restoring a model after
--                a failure), admin, scheduled (a briefing or the research loop)
--   phases_json  {"waiting": iso, "unloading": iso, "loading": iso, ...}
--   error        a plain sentence for everyone; error_detail the raw cause,
--                returned to admins only
--   placement    gpu, partial (some layers on the processor) or cpu

CREATE TABLE IF NOT EXISTS assistant_model_switches (
    id            TEXT PRIMARY KEY,                   -- msw_<hex>
    requester_id  TEXT,                               -- NULL: the system
    reason        TEXT NOT NULL CHECK (reason IN
                  ('pick', 'turn', 'warm', 'fallback', 'admin', 'scheduled')),
    from_model    TEXT,
    to_model      TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN
                  ('waiting', 'unloading', 'loading', 'warming',
                   'ready', 'failed', 'cancelled', 'interrupted')),
    phases_json   TEXT NOT NULL DEFAULT '{}',
    load_seconds  REAL,
    placement     TEXT CHECK (placement IS NULL OR placement IN ('gpu', 'partial', 'cpu')),
    error_code    TEXT,
    error         TEXT,
    error_detail  TEXT,
    created_at    TEXT NOT NULL,
    finished_at   TEXT
);

CREATE INDEX IF NOT EXISTS idx_assistant_model_switches_created
    ON assistant_model_switches(created_at);
CREATE INDEX IF NOT EXISTS idx_assistant_model_switches_model
    ON assistant_model_switches(to_model, status);
CREATE INDEX IF NOT EXISTS idx_assistant_model_switches_requester
    ON assistant_model_switches(requester_id, created_at);

-- What each turn ran with (CHAT-THINK-11): thinking on or off, how much it
-- thought (chunks streamed, about one token each), how long, whether the
-- empty-answer retry or the thinking limit fired, and the time to the first
-- answer token (the "about 25 s" of CHAT-THINK-3).
ALTER TABLE assistant_turns ADD COLUMN model_id TEXT;
ALTER TABLE assistant_turns ADD COLUMN thinking INTEGER NOT NULL DEFAULT 0
    CHECK (thinking IN (0, 1));
ALTER TABLE assistant_turns ADD COLUMN reasoning_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE assistant_turns ADD COLUMN reasoning_seconds REAL NOT NULL DEFAULT 0;
ALTER TABLE assistant_turns ADD COLUMN reasoning_text TEXT NOT NULL DEFAULT '';
ALTER TABLE assistant_turns ADD COLUMN thought_while_off INTEGER NOT NULL DEFAULT 0
    CHECK (thought_while_off IN (0, 1));
ALTER TABLE assistant_turns ADD COLUMN empty_retry INTEGER NOT NULL DEFAULT 0
    CHECK (empty_retry IN (0, 1));
ALTER TABLE assistant_turns ADD COLUMN think_limit INTEGER NOT NULL DEFAULT 0
    CHECK (think_limit IN (0, 1));
ALTER TABLE assistant_turns ADD COLUMN first_answer_seconds REAL;
ALTER TABLE assistant_turns ADD COLUMN switch_id TEXT;

-- The person's last model and thinking choice per chat, so it holds across
-- a model switch, a reload and another device (CHAT-THINK-12). NULL: the
-- defaults.
ALTER TABLE assistant_conversations ADD COLUMN model_id TEXT;
ALTER TABLE assistant_conversations ADD COLUMN thinking INTEGER
    CHECK (thinking IS NULL OR thinking IN (0, 1));
