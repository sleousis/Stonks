-- two-way: one new table the version before never reads.
--
-- A viewer asks the admins to be made a trader (REQ-UX-ROLE-10).
-- accounts/access_requests.py is the only writer. One request per person
-- waits at a time; asking again a week later moves its sent_at.
CREATE TABLE IF NOT EXISTS access_requests (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status     TEXT NOT NULL DEFAULT 'sent'
               CHECK (status IN ('sent', 'granted', 'declined')),
    sent_at    TEXT NOT NULL,                        -- ISO-8601 UTC
    decided_at TEXT,
    decided_by TEXT,                                 -- the audit actor
    reason     TEXT,                                 -- why it was declined
    CHECK (status <> 'declined' OR length(reason) > 0)
);

CREATE INDEX IF NOT EXISTS idx_access_requests_user ON access_requests(user_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_access_requests_waiting
    ON access_requests(user_id) WHERE status = 'sent';
