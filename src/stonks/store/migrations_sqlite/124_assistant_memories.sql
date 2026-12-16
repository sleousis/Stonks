-- Explicit assistant memory (CHAT-MEM-12).
--
-- assistant_memories: short notes a person asked the assistant to keep.
-- Only the person writes them (the /remember command or the settings
-- sheet), never the model. They reach the prompt as untrusted data.
-- assistant_conversations.memory_off: a chat that leaves them out.
-- assistant_conversations.context_pct: the share of the model's context the
-- last answer used, so the context meter survives a reload (CHAT-MEM-5).
CREATE TABLE assistant_memories (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES users(id),
    text TEXT NOT NULL,
    source_conversation_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_assistant_memories_owner ON assistant_memories (owner_id, created_at);

ALTER TABLE assistant_conversations ADD COLUMN memory_off INTEGER NOT NULL DEFAULT 0;
ALTER TABLE assistant_conversations ADD COLUMN context_pct REAL;
