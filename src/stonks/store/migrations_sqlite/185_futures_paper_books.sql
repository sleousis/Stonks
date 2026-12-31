-- Paper futures held by a portfolio (REQ-LEAD-FUT-4). Research and paper
-- only: nothing here is an order and no broker reads it.
--
-- One book per portfolio, with paper money of its own. The money is not
-- part of the portfolio's cash or value. The futures_roll job marks each
-- book after the close and rolls what is due.
CREATE TABLE IF NOT EXISTS futures_paper_books (
    portfolio_id TEXT PRIMARY KEY REFERENCES portfolios(id) ON DELETE CASCADE,
    currency     TEXT NOT NULL,
    start_cash   REAL NOT NULL CHECK (start_cash > 0),
    cash         REAL NOT NULL,
    trade_cost   REAL NOT NULL DEFAULT 0,
    roll_cost    REAL NOT NULL DEFAULT 0,
    -- the last session the book was marked for
    last_day     TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS futures_paper_positions (
    portfolio_id TEXT NOT NULL REFERENCES futures_paper_books(portfolio_id) ON DELETE CASCADE,
    symbol       TEXT NOT NULL,
    quantity     INTEGER NOT NULL CHECK (quantity != 0),
    -- the price the book was last marked at
    last_price   REAL NOT NULL,
    PRIMARY KEY (portfolio_id, symbol)
);

CREATE TABLE IF NOT EXISTS futures_paper_fills (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id TEXT NOT NULL REFERENCES futures_paper_books(portfolio_id) ON DELETE CASCADE,
    day          TEXT NOT NULL,
    symbol       TEXT NOT NULL,
    quantity     INTEGER NOT NULL,
    price        REAL NOT NULL,
    cost         REAL NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('trade', 'roll')),
    created_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_futures_paper_fills_book ON futures_paper_fills(portfolio_id, id);

-- A roll that did not finish. sent_at stays NULL until the notice went to
-- the router, so a crash or a failed send is tried again by the next run.
CREATE TABLE IF NOT EXISTS futures_roll_alerts (
    portfolio_id TEXT NOT NULL REFERENCES futures_paper_books(portfolio_id) ON DELETE CASCADE,
    day          TEXT NOT NULL,
    symbol       TEXT NOT NULL,
    detail       TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    sent_at      TEXT,
    PRIMARY KEY (portfolio_id, day, symbol)
);
