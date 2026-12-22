-- portfolio_shares: the people a portfolio's owner lets read its order
-- tickets (REQ-EXEC-TKT-18). A share names an email, not a person, so adding
-- one never tells the owner whether that address has an account. It works
-- for the person who signs in with that email. Reading only: deciding a
-- ticket stays with the owner.
-- two-way: the version before ignores this table.

CREATE TABLE IF NOT EXISTS portfolio_shares (
    id           TEXT PRIMARY KEY,                   -- shr_<hex>
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    email        TEXT NOT NULL COLLATE NOCASE,       -- trimmed, lowercase
    created_at   TEXT NOT NULL,                      -- ISO-8601 UTC
    UNIQUE (portfolio_id, email)
);

CREATE INDEX IF NOT EXISTS idx_portfolio_shares_email ON portfolio_shares(email);
