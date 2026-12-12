-- What a portfolio's broker answered the last time a capability was used
-- (REQ-ADV-OPTLIVE-12, REQ-EXEC-BRK-18). Some capabilities are only known
-- by asking: without the IBKR options data add-on, option quotes come back
-- empty. One row per portfolio and capability, replaced at each check.
-- `execution/brokers/capability_checks.py` is the only writer.
CREATE TABLE IF NOT EXISTS broker_capability_checks (
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    capability   TEXT NOT NULL CHECK (length(trim(capability)) > 0),
    available    INTEGER NOT NULL CHECK (available IN (0, 1)),
    detail       TEXT,
    checked_at   TEXT NOT NULL,
    PRIMARY KEY (portfolio_id, capability)
);
