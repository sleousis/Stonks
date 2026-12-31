-- The deputy's yearly practice (REQ-OPS-ABS-6): an admin picks a paper
-- portfolio, the deputy stops it from their own account with the printed
-- page alone, and the day, the seconds it took and what was unclear stay
-- here. The stop itself is a row of risk_halts.

CREATE TABLE IF NOT EXISTS deputy_practices (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    status       TEXT NOT NULL
                 CHECK (status IN ('arranged', 'started', 'stopped', 'done', 'called_off')),
    portfolio_id TEXT NOT NULL,
    arranged_by  TEXT NOT NULL,
    arranged_at  TEXT NOT NULL,                      -- ISO-8601 UTC, like the others
    deputy       TEXT,                               -- the actor who started it
    started_at   TEXT,
    stopped_at   TEXT,
    seconds      REAL,                               -- from the start to the stop
    halt_id      INTEGER,
    unclear      TEXT,                               -- empty: nothing was unclear
    finished_at  TEXT
);

-- one open practice at a time
CREATE UNIQUE INDEX IF NOT EXISTS deputy_practices_open
    ON deputy_practices ((1)) WHERE status IN ('arranged', 'started', 'stopped');
