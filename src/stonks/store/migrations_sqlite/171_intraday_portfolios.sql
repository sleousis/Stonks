-- Live prices and intraday trading a person can start
-- (docs/requirements/lead.md, Gap 5).
--
-- account_profiles.day_trading_rule          which day trading rule the
--     broker applies to the account. NULL: not confirmed, so the strictest
--     (the old 25,000 USD count) holds (REQ-LEAD-INTRA-6).
-- account_profiles.day_trading_confirmed_on  the day the broker said so.
-- intraday_books                              one intraday strategy on one
--     of a person's own paper portfolios, set up in the console
--     (REQ-LEAD-INTRA-1). It is laid over [[engine.books]].
-- stream_gaps                                 the tickers that miss minutes
--     of the running session, so a restart still opens nothing on them
--     until they are filled (REQ-LEAD-LIVE-10).
-- intraday_sessions                           one row per intraday portfolio
--     and trading day: how much of the session it traded, and whether the
--     day's recording, replayed after the close, decides the same
--     (REQ-LEAD-INTRA-5). The real-money gate counts these rows
--     (REQ-LEAD-INTRA-4).

ALTER TABLE account_profiles ADD COLUMN day_trading_rule TEXT
    CHECK (day_trading_rule IS NULL
           OR day_trading_rule IN ('pattern_day_trader', 'intraday_margin', 'none'));
ALTER TABLE account_profiles ADD COLUMN day_trading_confirmed_on TEXT;

CREATE TABLE IF NOT EXISTS intraday_books (
    portfolio_id   TEXT PRIMARY KEY REFERENCES portfolios(id),
    strategy_id    TEXT NOT NULL,
    tickers_json   TEXT NOT NULL,
    sessions_json  TEXT NOT NULL,
    loss_limit     REAL NOT NULL,
    close_at_limit INTEGER NOT NULL DEFAULT 0,
    initial_cash   REAL NOT NULL,
    enabled        INTEGER NOT NULL DEFAULT 1,
    created_by     TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stream_gaps (
    ticker       TEXT PRIMARY KEY,
    day          TEXT NOT NULL,
    first_minute TEXT NOT NULL,
    last_minute  TEXT NOT NULL,
    reason       TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS intraday_sessions (
    portfolio_id  TEXT NOT NULL,
    day           TEXT NOT NULL,
    run_id        TEXT,
    -- 1: no real money was at risk that day
    paper         INTEGER NOT NULL,
    -- 1: it traded the session from its first half hour to its close
    finished      INTEGER NOT NULL,
    decisions     INTEGER NOT NULL,
    orders        INTEGER NOT NULL,
    filled_orders INTEGER NOT NULL,
    -- waiting: not replayed yet. not_checked: it could not be replayed.
    check_status  TEXT NOT NULL
                  CHECK (check_status IN ('waiting', 'same', 'differs', 'not_checked')),
    -- the differences in plain words (JSON list), or why there was no replay
    check_json    TEXT NOT NULL DEFAULT '[]',
    checked_at    TEXT,
    PRIMARY KEY (portfolio_id, day)
);
