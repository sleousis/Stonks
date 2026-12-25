-- Splits and dividends that arrive late, and fills of an order that
-- crossed a split.
--
-- 1. corporate_action_ledger.booked_on: the trading day of the run that
--    booked the event. Snapshots from the ex-date to the day before it do
--    not show the event yet, so a later event that counts shares there has
--    to add it. NULL: not known, read as booked on its ex-date.
-- 2. corporate_action_revisions: what a ledger row said before a split that
--    arrived later changed the dividend it holds. A tax file reads the row
--    as it was when the file's data was fixed.
-- 3. fills.split_factor: the splits a fill's quantity and price were moved
--    through while its order was still working. quantity / split_factor and
--    price * split_factor are the trade as it was made.
--
-- two-way: it only adds columns and a table, and fills the new column. An
-- older release reads every row as before.

ALTER TABLE corporate_action_ledger ADD COLUMN booked_on TEXT;   -- ISO date

UPDATE corporate_action_ledger
   SET booked_on = (SELECT MAX(s.as_of) FROM portfolio_snapshots s
                     WHERE s.tick_id = corporate_action_ledger.tick_id);

CREATE TABLE IF NOT EXISTS corporate_action_revisions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id    TEXT NOT NULL,
    ticker          TEXT NOT NULL,
    ex_date         TEXT NOT NULL,                 -- ISO date
    kind            TEXT NOT NULL CHECK (kind IN ('split', 'dividend')),
    quantity_before REAL NOT NULL,
    cash_delta      REAL NOT NULL,
    replaced_at     TEXT NOT NULL                  -- ISO-8601 UTC
);
CREATE INDEX IF NOT EXISTS idx_corporate_action_revisions_event
    ON corporate_action_revisions(portfolio_id, ticker, ex_date, kind);

ALTER TABLE fills ADD COLUMN split_factor REAL NOT NULL DEFAULT 1 CHECK (split_factor > 0);
