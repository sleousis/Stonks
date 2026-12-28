-- Where an object the assistant created came from (CHAT-TOOL-10).
--
-- One row per object a chat tool created: a price alert, a strategy draft,
-- a job or a watchlist. Its home page reads this to say "Created by
-- assistant" with a link back to the chat. The first chat to create an
-- object keeps it. Rows stay when the chat is deleted, and the reader then
-- leaves the link out.

CREATE TABLE IF NOT EXISTS assistant_created_objects (
    kind            TEXT NOT NULL
        CHECK (kind IN ('price_alert', 'strategy_draft', 'job', 'watchlist')),
    object_id       TEXT NOT NULL,
    user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    conversation_id TEXT NOT NULL,
    tool_call_id    TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    PRIMARY KEY (kind, object_id)
);

CREATE INDEX IF NOT EXISTS idx_assistant_created_objects_user
    ON assistant_created_objects (user_id, kind);
