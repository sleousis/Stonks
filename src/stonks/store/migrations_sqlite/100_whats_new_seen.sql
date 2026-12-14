-- Which What's new notes a person has seen (REQ-UX-NEWS-4).
--
-- One row per note, not one "last seen" day: pull requests merge out of
-- order, so a note with an older day can arrive after the person looked.
-- note_id is the note's file name in src/stonks/whats_new/notes.
CREATE TABLE IF NOT EXISTS whats_new_seen (
    user_id TEXT NOT NULL REFERENCES users(id),
    note_id TEXT NOT NULL,
    seen_at TEXT NOT NULL,
    PRIMARY KEY (user_id, note_id)
);
