-- Each month of a live portfolio checked against the broker's own
-- statement (REQ-LEAD-SEAL-7).
--
-- One row each time a month's result changes. The latest row of a month is
-- its mark:
--   status        checked: every fill, fee, dividend and cash flow of the
--                 month matches the statement. differs: `differences`
--                 items do not. waiting: no statement covers the whole
--                 month yet, or a dividend's payment is still ahead.
--                 no_statement: the statements start after the month.
--   compared_json how many fills, fees, dividends and cash flows were compared.
--   items_json    each item that differs (production.live.broker_month.MonthDifference).
--   statement_to  the last day the statements cover from the month's start.
-- Rows are never changed or deleted.

CREATE TABLE IF NOT EXISTS broker_month_checks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id  TEXT NOT NULL,
    month         TEXT NOT NULL,                      -- YYYY-MM
    status        TEXT NOT NULL
                  CHECK (status IN ('checked', 'differs', 'waiting', 'no_statement')),
    differences   INTEGER NOT NULL DEFAULT 0 CHECK (differences >= 0),
    pending       INTEGER NOT NULL DEFAULT 0 CHECK (pending >= 0),
    compared_json TEXT NOT NULL DEFAULT '{}',
    items_json    TEXT NOT NULL DEFAULT '[]',
    statement_to  TEXT,                               -- ISO date
    checked_at    TEXT NOT NULL                       -- ISO-8601 UTC
);

CREATE INDEX IF NOT EXISTS idx_broker_month_checks
    ON broker_month_checks(portfolio_id, month, id);

CREATE TRIGGER IF NOT EXISTS broker_month_checks_no_update
BEFORE UPDATE ON broker_month_checks
BEGIN
    SELECT RAISE(ABORT, 'broker_month_checks is append-only');
END;

CREATE TRIGGER IF NOT EXISTS broker_month_checks_no_delete
BEFORE DELETE ON broker_month_checks
BEGIN
    SELECT RAISE(ABORT, 'broker_month_checks is append-only');
END;
