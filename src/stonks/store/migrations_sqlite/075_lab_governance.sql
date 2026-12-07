-- Owner decisions LAB2 and STRAT5 (2026-12-06).
--
-- lab_lockbox_openings  an admin let a lab run or sweep read the lockbox,
--                       the last months kept back from every run
--                       (REQ-LAB-DATA-12): the strategy class, who, why,
--                       the window and the job. Append-only.
-- strategy_reviews      an admin reviewed an approved strategy
--                       (REQ-STRAT-MON-4): who, when and notes. The next
--                       review is due a set number of days after the last
--                       review, or after approval when there is none.
--                       Append-only.

CREATE TABLE IF NOT EXISTS lab_lockbox_openings (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_class  TEXT NOT NULL,
    opened_by       TEXT NOT NULL,
    reason          TEXT NOT NULL,
    lockbox_start   TEXT NOT NULL,
    window_start    TEXT NOT NULL,
    window_end      TEXT NOT NULL,
    job_id          TEXT,
    opened_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_lab_lockbox_openings_class
    ON lab_lockbox_openings(strategy_class, id);

CREATE TABLE IF NOT EXISTS strategy_reviews (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id  TEXT NOT NULL,
    reviewed_by  TEXT NOT NULL,
    reviewed_at  TEXT NOT NULL,
    notes        TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_strategy_reviews_strategy
    ON strategy_reviews(strategy_id, id);

CREATE TRIGGER IF NOT EXISTS lab_lockbox_openings_no_update
BEFORE UPDATE ON lab_lockbox_openings
BEGIN
    SELECT RAISE(ABORT, 'lab_lockbox_openings is append-only');
END;

CREATE TRIGGER IF NOT EXISTS lab_lockbox_openings_no_delete
BEFORE DELETE ON lab_lockbox_openings
BEGIN
    SELECT RAISE(ABORT, 'lab_lockbox_openings is append-only');
END;

CREATE TRIGGER IF NOT EXISTS strategy_reviews_no_update
BEFORE UPDATE ON strategy_reviews
BEGIN
    SELECT RAISE(ABORT, 'strategy_reviews is append-only');
END;

CREATE TRIGGER IF NOT EXISTS strategy_reviews_no_delete
BEFORE DELETE ON strategy_reviews
BEGIN
    SELECT RAISE(ABORT, 'strategy_reviews is append-only');
END;
