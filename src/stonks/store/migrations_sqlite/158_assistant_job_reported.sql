-- two-way: the old version ignores the column.
-- The chat that started a job shows its result by itself (CHAT-FAIL-36).
--
-- `reported_at` is set once a job's end was dealt with in its chat: a line
-- was added, or the chat had shown the end already. Jobs that ended before
-- this change count as reported, so an old chat gets no late lines.
ALTER TABLE assistant_created_objects ADD COLUMN reported_at TEXT;

UPDATE assistant_created_objects SET reported_at = created_at
WHERE NOT (kind = 'job' AND EXISTS (
    SELECT 1 FROM jobs j WHERE j.id = object_id AND j.finished_at IS NULL
));

CREATE INDEX IF NOT EXISTS idx_assistant_created_objects_unreported
    ON assistant_created_objects (object_id) WHERE kind = 'job' AND reported_at IS NULL;
