-- Event rules in the price alert editor, and drop-out alerts on screens.
--
-- 1. price_alert_rules takes two more conditions, earnings_within and
--    ex_dividend_within, with days_ahead: the alert fires when a ticker
--    reports, or goes ex-dividend, within that many days (REQ-NOTIF-EVENT-3).
--    The CHECKs on the table change, so it is rebuilt. Dropping it would
--    cascade into price_alert_state and price_alert_events, so those two are
--    copied out and rebuilt with it. Every row, id and counter stays.
--    A LATER MIGRATION OR A RENUMBER: this rebuild must name every column the
--    tables have when it runs (test_migration_160 checks none is lost).
-- 2. price_alert_events.price may be NULL (an event has no price), and
--    event_date is the day the alert named. A moved date is told from it.
-- 3. screen_alerts.notify_dropped: also tell the owner about names that left
--    the screen (REQ-UNIV-SALRT-6). screen_alert_events.dropped_json keeps
--    them, next to the names that newly match.
--
-- one-way: the version before cannot read a rule with a new condition. Its
-- price alert check and page would fail on one.

CREATE TEMP TABLE _seq_160 AS
    SELECT name, seq FROM sqlite_sequence WHERE name = 'price_alert_events';
CREATE TEMP TABLE _state_160 AS SELECT * FROM price_alert_state;
CREATE TEMP TABLE _events_160 AS SELECT * FROM price_alert_events;
CREATE TEMP TABLE _rules_160 AS SELECT * FROM price_alert_rules;

DROP TABLE price_alert_state;
DROP TABLE price_alert_events;
DROP TABLE price_alert_rules;

CREATE TABLE price_alert_rules (
    id             TEXT PRIMARY KEY,                -- pal_<hex>
    owner_id       TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name           TEXT,
    target_kind    TEXT NOT NULL CHECK (target_kind IN ('ticker', 'watchlist')),
    ticker         TEXT,
    watchlist_id   TEXT REFERENCES watchlists(id) ON DELETE CASCADE,
    condition      TEXT NOT NULL
                   CHECK (condition IN ('crosses_above', 'crosses_below', 'moves_pct',
                                        'earnings_within', 'ex_dividend_within')),
    level          REAL,
    pct            REAL CHECK (pct IS NULL OR pct > 0),
    window_days    INTEGER CHECK (window_days IS NULL OR window_days > 0),
    enabled        INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    trigger_mode   TEXT NOT NULL DEFAULT 'once' CHECK (trigger_mode IN ('once', 'every')),
    cooldown_hours INTEGER CHECK (cooldown_hours IS NULL OR cooldown_hours >= 0),
    expires_on     TEXT,                            -- ISO date, last day checked
    -- From migration 156: the band that re-arms a crossing, and the daily
    -- runs in a row without a close, with those tickers (a JSON list).
    rearm_pct      REAL CHECK (rearm_pct IS NULL OR rearm_pct >= 0),
    no_price_runs  INTEGER NOT NULL DEFAULT 0,
    no_price_tickers_json TEXT,
    -- Event conditions: how many calendar days ahead to look.
    days_ahead     INTEGER CHECK (days_ahead IS NULL OR days_ahead BETWEEN 1 AND 30),
    CHECK ((target_kind = 'ticker' AND ticker IS NOT NULL AND watchlist_id IS NULL)
        OR (target_kind = 'watchlist' AND watchlist_id IS NOT NULL AND ticker IS NULL)),
    CHECK ((condition IN ('crosses_above', 'crosses_below') AND level IS NOT NULL)
        OR (condition = 'moves_pct' AND pct IS NOT NULL AND window_days IS NOT NULL)
        OR (condition IN ('earnings_within', 'ex_dividend_within') AND days_ahead IS NOT NULL))
);

INSERT INTO price_alert_rules (id, owner_id, name, target_kind, ticker, watchlist_id, condition,
    level, pct, window_days, enabled, created_at, updated_at, trigger_mode, cooldown_hours,
    expires_on, rearm_pct, no_price_runs, no_price_tickers_json)
SELECT id, owner_id, name, target_kind, ticker, watchlist_id, condition, level, pct, window_days,
    enabled, created_at, updated_at, trigger_mode, cooldown_hours, expires_on,
    rearm_pct, no_price_runs, no_price_tickers_json
FROM _rules_160 ORDER BY rowid;

CREATE INDEX IF NOT EXISTS idx_price_alert_rules_owner ON price_alert_rules(owner_id);

CREATE TABLE price_alert_state (
    rule_id          TEXT NOT NULL REFERENCES price_alert_rules(id) ON DELETE CASCADE,
    ticker           TEXT NOT NULL,
    last_price       REAL NOT NULL,
    last_observed_at TEXT NOT NULL,                 -- ISO date or timestamp
    -- 0 from a firing until the price moved back past its band.
    armed            INTEGER NOT NULL DEFAULT 1 CHECK (armed IN (0, 1)),
    PRIMARY KEY (rule_id, ticker)
);

INSERT INTO price_alert_state (rule_id, ticker, last_price, last_observed_at, armed)
SELECT rule_id, ticker, last_price, last_observed_at, armed FROM _state_160;

CREATE TABLE price_alert_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id         TEXT NOT NULL REFERENCES price_alert_rules(id) ON DELETE CASCADE,
    owner_id        TEXT NOT NULL,
    ticker          TEXT NOT NULL,
    observed_at     TEXT NOT NULL,
    price           REAL,                           -- NULL: an event, not a price
    detail          TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    event_date      TEXT,                           -- ISO date an event alert named
    UNIQUE (rule_id, ticker, observed_at)
);

INSERT INTO price_alert_events (id, rule_id, owner_id, ticker, observed_at, price, detail,
    created_at)
SELECT id, rule_id, owner_id, ticker, observed_at, price, detail, created_at FROM _events_160;

CREATE INDEX IF NOT EXISTS idx_price_alert_events_owner ON price_alert_events(owner_id, id);

UPDATE sqlite_sequence
   SET seq = max(seq, (SELECT seq FROM _seq_160))
 WHERE name = 'price_alert_events' AND EXISTS (SELECT 1 FROM _seq_160);
INSERT INTO sqlite_sequence (name, seq)
SELECT name, seq FROM _seq_160
 WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'price_alert_events');

DROP TABLE _seq_160;
DROP TABLE _state_160;
DROP TABLE _events_160;
DROP TABLE _rules_160;

ALTER TABLE screen_alerts ADD COLUMN notify_dropped INTEGER NOT NULL DEFAULT 0
    CHECK (notify_dropped IN (0, 1));
ALTER TABLE screen_alert_events ADD COLUMN dropped_json TEXT NOT NULL DEFAULT '[]';
