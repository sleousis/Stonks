-- A deposit or withdrawal recorded by mistake is corrected by a second row
-- that points at it (REQ-BOOKS-CF-7). The first row is never changed or
-- removed, so the ledger still says what was recorded and when.
--
-- reverses_id: the row this one takes back, NULL for an ordinary flow. The
-- unique index allows one reversal per row.
ALTER TABLE portfolio_cash_flows ADD COLUMN reverses_id INTEGER
    REFERENCES portfolio_cash_flows(id);

CREATE UNIQUE INDEX IF NOT EXISTS idx_portfolio_cash_flows_reverses
    ON portfolio_cash_flows(reverses_id) WHERE reverses_id IS NOT NULL;
