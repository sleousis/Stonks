-- The monthly sampled check of stored history (REQ-LEAD-HIST-13): one row
-- per run with the match rate of each half against its gate. check_json is
-- SampleCheck.to_dict() (stonks.production.sample_check), misses included.
CREATE TABLE IF NOT EXISTS sample_checks (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    ran_at                TEXT NOT NULL,
    source                TEXT NOT NULL,
    seed                  INTEGER,
    price_compared        INTEGER NOT NULL,
    price_match_rate      REAL,
    price_min_rate        REAL NOT NULL,
    statement_compared    INTEGER NOT NULL,
    statement_match_rate  REAL,
    statement_min_rate    REAL NOT NULL,
    alert                 INTEGER NOT NULL,
    check_json            TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sample_checks_ran_at ON sample_checks(ran_at);
