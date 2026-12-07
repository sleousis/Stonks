-- A queued chat message open for editing waits (CHAT-QUEUE-2).
--
-- editing_until  ISO time the edit hold lapses. While it is in the future the
--                row shows as waiting_edit and nothing in its chat starts.
--                A lease, so a closed tab never holds a queue for ever.
ALTER TABLE assistant_queue ADD COLUMN editing_until TEXT;
