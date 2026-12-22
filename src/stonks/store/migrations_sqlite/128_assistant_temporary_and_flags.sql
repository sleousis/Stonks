-- two-way: the old version ignores both columns.
-- A temporary chat (CHAT-PRIV-9): never listed, searched, exported or shared
-- for review, and erased with its events, turns and files once its last turn
-- ended longer ago than the reattach window. 0 for every other chat.
ALTER TABLE assistant_conversations ADD COLUMN temporary INTEGER NOT NULL DEFAULT 0;

-- A tool result that reads like instructions to the model (CHAT-PRIV-10):
-- set when the audit row is written, so the append-only triggers still hold.
-- The admin usage page counts these per person, never with the text.
ALTER TABLE assistant_tool_audit ADD COLUMN injection_flag INTEGER NOT NULL DEFAULT 0;
