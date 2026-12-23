-- REQ-LEAD-IDEA-3: each built-in idea is checked again every month on current
-- data. One row per check, never updated. The newest row of an idea is what
-- its entry shows: the date, how it stands now, and whether its result moved
-- beyond [lab.verify] tolerance from the stored result, with what changed.
--   state     no_result, held_up or did_not_hold_up (stonks.ideas.results)
--   changes   a JSON list of sentences, empty when nothing moved
--   error     a plain sentence when the check could not run, else NULL
CREATE TABLE IF NOT EXISTS idea_checks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    idea_id       TEXT NOT NULL,
    checked_at    TEXT NOT NULL,
    window_start  TEXT,
    window_end    TEXT,
    run_id        TEXT,
    state         TEXT NOT NULL,
    moved         INTEGER NOT NULL DEFAULT 0,
    changes       TEXT NOT NULL DEFAULT '[]',
    tolerance     REAL NOT NULL,
    error         TEXT
);

CREATE INDEX IF NOT EXISTS idx_idea_checks_idea ON idea_checks(idea_id, checked_at);
