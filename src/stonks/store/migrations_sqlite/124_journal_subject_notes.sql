-- Journal notes on a ticker or a playbook (CHAT-MSG-10).
--
-- journal_subject_notes   one note per row, private to its owner: an
--                         assistant answer saved with "Save to journal",
--                         its sources (the Stonks data its figures were
--                         checked against) and the as-of time of that data.
--                         subject_kind says whether the note is about a
--                         ticker (subject is the ticker, such as AAPL.US) or
--                         a playbook (subject is the playbook id). The chat
--                         and answer it came from are plain ids, so the note
--                         can open the chat at that answer and deleting the
--                         chat keeps the note. (journal_notes is the older
--                         table of notes on orders.)
--
-- two-way: a new table only, the previous release ignores it.

CREATE TABLE IF NOT EXISTS journal_subject_notes (
    id              TEXT PRIMARY KEY,                           -- jnote_<hex>
    owner_id        TEXT NOT NULL,
    subject_kind    TEXT NOT NULL CHECK (subject_kind IN ('ticker', 'playbook')),
    subject         TEXT NOT NULL CHECK (length(subject) BETWEEN 1 AND 64),
    body            TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 40000),
    sources_json    TEXT NOT NULL DEFAULT '[]',
    as_of           TEXT,                                       -- ISO UTC, the data's time
    conversation_id TEXT,
    message_id      INTEGER,
    created_by      TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_journal_subject_notes_subject
    ON journal_subject_notes(owner_id, subject_kind, subject, created_at);
