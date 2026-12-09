-- What the assistant may do in one chat (docs/design/assistant-chat.md,
-- "Live events"). `mode` is 'ask' (every change shows a confirm card),
-- 'auto' (research writes run without a card; orders stay suggestions for
-- Approvals) or 'research' (no writes, no order suggestions). NULL means
-- the chat predates modes: it reads `ask_before_change` (1 is 'ask', 0 is
-- 'auto'). `ask_before_change` is still written from the mode, so older
-- consoles keep working.
--
-- `assistant_tool_allows` holds the tools a person allowed for the rest of
-- one chat with "Yes, and don't ask again". `app/assistant_chat.py` is the
-- only writer. A suggested order is never allowed here: it always goes to
-- Approvals.
ALTER TABLE assistant_conversations ADD COLUMN mode TEXT
    CHECK (mode IS NULL OR mode IN ('ask', 'auto', 'research'));

CREATE TABLE IF NOT EXISTS assistant_tool_allows (
    conversation_id TEXT NOT NULL REFERENCES assistant_conversations(id) ON DELETE CASCADE,
    tool            TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    PRIMARY KEY (conversation_id, tool)
);

-- Rewind's "Summarize from here": a summary may cover the end of a branch
-- (`first_message_id` to `last_message_id`) instead of its start. NULL
-- keeps the older meaning, everything up to `last_message_id`.
ALTER TABLE assistant_summaries ADD COLUMN first_message_id INTEGER;
