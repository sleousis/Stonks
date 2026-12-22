-- Read-only share links for one assistant chat (CHAT-LIST-9).
--
-- assistant_chat_shares   one link per chat at most. The link's token is
--                         never stored, only its SHA-256, so the state file
--                         alone cannot open a link. frozen_json is the chat's
--                         active path as it was when the link was made, with
--                         account numbers and IBANs masked (CHAT-PRIV-12) and
--                         tool arguments and results left out unless
--                         show_tool_data is 1. The row goes with the chat
--                         when the chat is purged.
--
-- two-way: a new table only, the previous release ignores it.

CREATE TABLE IF NOT EXISTS assistant_chat_shares (
    id              TEXT PRIMARY KEY,                           -- share_<hex>
    conversation_id TEXT NOT NULL UNIQUE
                    REFERENCES assistant_conversations(id) ON DELETE CASCADE,
    owner_id        TEXT NOT NULL,
    token_hash      TEXT NOT NULL UNIQUE,
    show_tool_data  INTEGER NOT NULL DEFAULT 0 CHECK (show_tool_data IN (0, 1)),
    frozen_json     TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
