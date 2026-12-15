-- two-way: the old version ignores the columns.
-- Price alerts (REQ-NOTIF-PRICE-9, REQ-NOTIF-PRICE-13).
--
-- A crossing rule fires again only after the price moved back past its
-- level by `rearm_pct` percent (NULL means the default, 0.5). `armed` is 0
-- per rule and ticker from a firing until that happens.
ALTER TABLE price_alert_rules ADD COLUMN rearm_pct REAL CHECK (rearm_pct IS NULL OR rearm_pct >= 0);
ALTER TABLE price_alert_state ADD COLUMN armed INTEGER NOT NULL DEFAULT 1 CHECK (armed IN (0, 1));

-- Daily runs in a row in which a ticker of the rule had no close, and
-- those tickers (a JSON list) as of the last run. Reset by a run that
-- found a close for every ticker.
ALTER TABLE price_alert_rules ADD COLUMN no_price_runs INTEGER NOT NULL DEFAULT 0;
ALTER TABLE price_alert_rules ADD COLUMN no_price_tickers_json TEXT;
