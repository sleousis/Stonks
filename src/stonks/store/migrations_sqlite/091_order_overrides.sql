-- One-time admin overrides of a blocked manual order (REQ-PORT-PRE-11,
-- RTS 6 Art. 15(6)). An admin with a fresh second factor lets one order
-- that a named risk rule blocks through once, with a reason. The limit
-- itself never changes. A row is written when the override is granted and
-- updated once, when an order uses it (used_at, used_by_order). It is never
-- deleted. `production/order_overrides.py` is the only writer.
CREATE TABLE IF NOT EXISTS order_overrides (
    id            TEXT PRIMARY KEY,
    portfolio_id  TEXT NOT NULL REFERENCES portfolios(id),
    ticker        TEXT NOT NULL CHECK (length(trim(ticker)) > 0),
    side          TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    max_quantity  REAL NOT NULL CHECK (max_quantity > 0),
    rule          TEXT NOT NULL CHECK (length(trim(rule)) > 0),
    reason        TEXT NOT NULL CHECK (length(trim(reason)) >= 3),
    granted_by    TEXT NOT NULL,
    granted_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    used_at       TEXT,
    used_by_order TEXT
);

CREATE INDEX IF NOT EXISTS order_overrides_portfolio
    ON order_overrides (portfolio_id, granted_at);

CREATE TRIGGER IF NOT EXISTS order_overrides_no_delete
BEFORE DELETE ON order_overrides
BEGIN
    SELECT RAISE(ABORT, 'order_overrides is append-only');
END;

CREATE TRIGGER IF NOT EXISTS order_overrides_use_once
BEFORE UPDATE ON order_overrides
WHEN OLD.used_at IS NOT NULL
  OR NEW.used_at IS NULL
  OR NEW.used_by_order IS NULL
  OR NEW.id IS NOT OLD.id
  OR NEW.portfolio_id IS NOT OLD.portfolio_id
  OR NEW.ticker IS NOT OLD.ticker
  OR NEW.side IS NOT OLD.side
  OR NEW.max_quantity IS NOT OLD.max_quantity
  OR NEW.rule IS NOT OLD.rule
  OR NEW.reason IS NOT OLD.reason
  OR NEW.granted_by IS NOT OLD.granted_by
  OR NEW.granted_at IS NOT OLD.granted_at
  OR NEW.expires_at IS NOT OLD.expires_at
BEGIN
    SELECT RAISE(ABORT, 'an order override is used once and never edited');
END;
