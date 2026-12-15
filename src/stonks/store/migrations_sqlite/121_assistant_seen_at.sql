-- two-way: the old version ignores the column.
-- When the person last saw a chat (CHAT-FAIL-25): set with seen_seq by
-- ChatStore.mark_seen while the chat is open and visible. The chat shows one
-- line for each thing that happened after it (an answer, a suggested order,
-- a lab run, a halt). NULL means never seen since this column came, so no
-- lines show.
ALTER TABLE assistant_conversations ADD COLUMN seen_at TEXT;
