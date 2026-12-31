-- Tickers whose daily prices come from another source for good
-- (REQ-DATA-LOSS-6). A move starts only after the last 60 shared sessions
-- were compared. One that differs too much is held until an admin decides.
-- A row is one move and keeps what the comparison found.

CREATE TABLE IF NOT EXISTS source_moves (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker        TEXT NOT NULL,
    from_source   TEXT NOT NULL,
    to_source     TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('held', 'active', 'refused', 'ended')),
    sessions      INTEGER NOT NULL,                  -- shared sessions compared
    differing     INTEGER NOT NULL,                  -- of them, over the limit
    worst_gap     REAL,                              -- 0.01 = 1 percent
    worst_day     TEXT,                              -- YYYY-MM-DD
    detail        TEXT NOT NULL,
    reason        TEXT NOT NULL,
    requested_by  TEXT NOT NULL,
    requested_at  TEXT NOT NULL,                     -- ISO-8601 UTC
    decided_by    TEXT,
    decided_at    TEXT,
    decide_reason TEXT,
    CHECK (from_source <> to_source)
);

-- one open move per ticker
CREATE UNIQUE INDEX IF NOT EXISTS source_moves_open
    ON source_moves (ticker) WHERE status IN ('held', 'active');
