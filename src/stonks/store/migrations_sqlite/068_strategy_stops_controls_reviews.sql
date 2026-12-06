-- Owner decisions PORT5 and PORT8 (2026-12-06).
--
-- strategy_stops     a person stopped one strategy in one of their own
--                    portfolios (REQ-PORT-HALT-23): its new buys and short
--                    sales are dropped there, its exits still go through.
--                    One open row per (portfolio, strategy). Rows are kept:
--                    a resume only sets cleared_at, cleared_by and
--                    clear_reason, once, as for risk_halts.
-- controls_reviews   the quarterly controls review an admin signed off
--                    (REQ-PORT-PRE-12): the quarter, who, when, notes and
--                    the checklist as it read at sign-off. Append-only.

CREATE TABLE IF NOT EXISTS strategy_stops (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id  TEXT NOT NULL,
    strategy_id   TEXT NOT NULL,
    user_id       TEXT NOT NULL,                     -- the portfolio's owner
    reason        TEXT NOT NULL,
    stopped_by    TEXT NOT NULL,
    stopped_at    TEXT NOT NULL,
    cleared_at    TEXT,
    cleared_by    TEXT,
    clear_reason  TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_strategy_stops_open
    ON strategy_stops(portfolio_id, strategy_id) WHERE cleared_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_strategy_stops_user ON strategy_stops(user_id, id);

CREATE TRIGGER IF NOT EXISTS strategy_stops_no_delete
BEFORE DELETE ON strategy_stops
BEGIN
    SELECT RAISE(ABORT, 'strategy_stops is append-only');
END;

CREATE TRIGGER IF NOT EXISTS strategy_stops_clear_only
BEFORE UPDATE ON strategy_stops
WHEN OLD.cleared_at IS NOT NULL
  OR NEW.portfolio_id IS NOT OLD.portfolio_id
  OR NEW.strategy_id IS NOT OLD.strategy_id
  OR NEW.user_id IS NOT OLD.user_id
  OR NEW.reason IS NOT OLD.reason
  OR NEW.stopped_by IS NOT OLD.stopped_by
  OR NEW.stopped_at IS NOT OLD.stopped_at
BEGIN
    SELECT RAISE(ABORT, 'a strategy stop can only be resumed, once');
END;

CREATE TABLE IF NOT EXISTS controls_reviews (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    quarter         TEXT NOT NULL,                   -- e.g. 2026-Q4
    signed_off_by   TEXT NOT NULL,
    signed_off_at   TEXT NOT NULL,
    notes           TEXT NOT NULL DEFAULT '',
    checklist_json  TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_controls_reviews_quarter ON controls_reviews(quarter, id);

CREATE TRIGGER IF NOT EXISTS controls_reviews_no_update
BEFORE UPDATE ON controls_reviews
BEGIN
    SELECT RAISE(ABORT, 'controls_reviews is append-only');
END;

CREATE TRIGGER IF NOT EXISTS controls_reviews_no_delete
BEFORE DELETE ON controls_reviews
BEGIN
    SELECT RAISE(ABORT, 'controls_reviews is append-only');
END;
