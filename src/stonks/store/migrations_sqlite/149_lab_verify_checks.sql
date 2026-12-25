-- Lab verify checks (REQ-LAB-STATE-3, REQ-LAB-REPRO-7).
--
-- One row per result each `stonks lab verify` run checked, from the
-- console, the CLI or the weekly lab_verify job. The ledger reads the
-- latest row of a run: when it moved, or the data or the universe under it
-- changed, the result is labelled stale with the date of that check.
-- Rows are never updated. Additive: the old version ignores the table.
CREATE TABLE IF NOT EXISTS lab_verify_checks (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    target           TEXT NOT NULL,          -- the lab run or strategy id asked for
    kind             TEXT NOT NULL CHECK (kind IN ('run', 'strategy')),
    run_id           TEXT,                   -- the lab run behind it, NULL when unknown
    checked_at       TEXT NOT NULL,          -- ISO UTC
    moved            INTEGER NOT NULL CHECK (moved IN (0, 1)),
    stale            INTEGER NOT NULL CHECK (stale IN (0, 1)),
    stored_score     REAL,
    current_score    REAL,
    report_json      TEXT NOT NULL,          -- the whole report, as the API shows it
    checked_by       TEXT                    -- user id, NULL for the scheduler or the CLI
);

CREATE INDEX IF NOT EXISTS idx_lab_verify_checks_run ON lab_verify_checks(run_id, checked_at);
CREATE INDEX IF NOT EXISTS idx_lab_verify_checks_target ON lab_verify_checks(target, checked_at);

CREATE TRIGGER IF NOT EXISTS lab_verify_checks_no_update
BEFORE UPDATE ON lab_verify_checks
BEGIN
    SELECT RAISE(ABORT, 'lab_verify_checks is append-only');
END;
