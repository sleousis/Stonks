-- The real-money track record (docs/requirements/lead.md, Gap 1).
--
-- live_path_steps    the owner's ticks on the path steps Stonks cannot see
--                    (account approved and funded, second username, ...),
--                    one row per tick or untick, never changed
--                    (REQ-LEAD-START-2). The latest row per step wins.
-- live_record_days   three returns of a real-money portfolio for the same
--                    session: its own, its model book's and the replayed
--                    backtest's. A missing one is NULL with its reason,
--                    never zero (REQ-LEAD-GAP-1).
-- live_expectations  the frozen expectation stored with the move to
--                    live_small (REQ-LEAD-GAP-5). Append-only.

CREATE TABLE IF NOT EXISTS live_path_steps (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id),
    step         TEXT NOT NULL CHECK (length(trim(step)) > 0),
    done         INTEGER NOT NULL CHECK (done IN (0, 1)),
    actor        TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    created_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_live_path_steps ON live_path_steps(portfolio_id, step, id);

CREATE TRIGGER IF NOT EXISTS live_path_steps_no_update
BEFORE UPDATE ON live_path_steps
BEGIN
    SELECT RAISE(ABORT, 'live_path_steps is append-only');
END;

CREATE TRIGGER IF NOT EXISTS live_path_steps_no_delete
BEFORE DELETE ON live_path_steps
BEGIN
    SELECT RAISE(ABORT, 'live_path_steps is append-only');
END;

CREATE TABLE IF NOT EXISTS live_record_days (
    portfolio_id   TEXT NOT NULL REFERENCES portfolios(id),
    session_date   TEXT NOT NULL,
    stage          TEXT NOT NULL,
    live_return    REAL,
    live_missing   TEXT,
    model_return   REAL,
    model_missing  TEXT,
    replay_return  REAL,
    replay_missing TEXT,
    computed_at    TEXT NOT NULL,
    PRIMARY KEY (portfolio_id, session_date),
    CHECK ((live_return IS NULL) = (live_missing IS NOT NULL)),
    CHECK ((model_return IS NULL) = (model_missing IS NOT NULL)),
    CHECK ((replay_return IS NULL) = (replay_missing IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS live_expectations (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id      TEXT NOT NULL REFERENCES portfolios(id),
    stage_change_id   INTEGER,
    first_day         TEXT NOT NULL,
    expectation_json  TEXT NOT NULL,
    created_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_live_expectations ON live_expectations(portfolio_id, id);

CREATE TRIGGER IF NOT EXISTS live_expectations_no_update
BEFORE UPDATE ON live_expectations
BEGIN
    SELECT RAISE(ABORT, 'live_expectations is frozen');
END;

CREATE TRIGGER IF NOT EXISTS live_expectations_no_delete
BEFORE DELETE ON live_expectations
BEGIN
    SELECT RAISE(ABORT, 'live_expectations is frozen');
END;
