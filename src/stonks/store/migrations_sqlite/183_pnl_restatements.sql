-- Past P&L days restated by a cause that no snapshot of the day shows
-- (REQ-PORT-PNL-19): a split or a dividend that reached the lake after its
-- ex-date. The simulated book books it that night, so the snapshots from
-- the ex-date to the day before were short of it.
--
-- A row adds to one snapshot's value and never touches the snapshot: the
-- next run reads its cash and shares from there. It counts only while that
-- snapshot is the newest of its day. Rows are never updated or deleted.

CREATE TABLE IF NOT EXISTS pnl_restatements (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id   TEXT NOT NULL,
    as_of          TEXT NOT NULL,                 -- the day restated
    snapshot_id    INTEGER NOT NULL,              -- the snapshot it adds to
    previous_value REAL NOT NULL,
    new_value      REAL NOT NULL,
    cause          TEXT NOT NULL,                 -- split or dividend
    ticker         TEXT NOT NULL,
    event_date     TEXT NOT NULL,                 -- its ex-date
    tick_id        TEXT,
    recorded_at    TEXT NOT NULL                  -- ISO-8601 UTC
);

CREATE INDEX IF NOT EXISTS idx_pnl_restatements_portfolio
    ON pnl_restatements (portfolio_id, as_of);

CREATE TRIGGER IF NOT EXISTS pnl_restatements_no_update
BEFORE UPDATE ON pnl_restatements
BEGIN
    SELECT RAISE(ABORT, 'pnl_restatements is append-only');
END;

CREATE TRIGGER IF NOT EXISTS pnl_restatements_no_delete
BEFORE DELETE ON pnl_restatements
BEGIN
    SELECT RAISE(ABORT, 'pnl_restatements is append-only');
END;
