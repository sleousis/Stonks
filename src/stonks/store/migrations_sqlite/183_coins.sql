-- Live coins: fees taken in the coin, coins from outside, and what a
-- portfolio chose for its coins (REQ-LEAD-COIN-1, -12, -13, -17).

-- A crypto exchange may take its fee in the coin. ``fills.quantity`` is what
-- the holding changed by, ``fee_units`` the coins the fee took (below zero
-- for a sale), so ``quantity + fee_units`` is what the order filled. ``fee``
-- holds the fee's value at the fill price, in the trade's currency.
ALTER TABLE fills ADD COLUMN fee_units REAL NOT NULL DEFAULT 0;
ALTER TABLE fills ADD COLUMN fee_coin TEXT;

-- What a portfolio chose for its coins. No row: nothing chosen.
CREATE TABLE portfolio_coin_settings (
    portfolio_id   TEXT PRIMARY KEY REFERENCES portfolios(id) ON DELETE CASCADE,
    -- the only currency its coins are bought and sold in
    quote_currency TEXT,
    -- the route whose fees its costs use (stonks.backtest.crypto_fees)
    fee_route      TEXT,
    updated_by     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

-- Changes to the coins a portfolio's strategies own that no fill made:
-- a coin from outside the trader handed over (adopted), took back
-- (released), or moved out of the exchange (withdrawn). Append only.
CREATE TABLE coin_holding_changes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    ticker       TEXT NOT NULL,
    quantity     REAL NOT NULL CHECK (quantity <> 0),
    kind         TEXT NOT NULL CHECK (kind IN ('adopted', 'released', 'withdrawn')),
    -- the coin's price then, in the ticker's own quote currency
    price        REAL,
    at           TEXT NOT NULL,
    by_actor     TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX ix_coin_holding_changes ON coin_holding_changes (portfolio_id, at);
CREATE TRIGGER coin_holding_changes_no_update BEFORE UPDATE ON coin_holding_changes
BEGIN SELECT RAISE(ABORT, 'coin_holding_changes is append only'); END;
