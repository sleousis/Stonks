-- The intraday engine's history and the owners of its orders.
--
-- engine_events (REQ-ADV-IMON-12): one row per engine start, stop, crash,
-- crash limit, flatten and halt, with the time, the actor and the reason.
-- The admin reads it in the console. Append-only: rows are never updated
-- or deleted. `engine/history.py` is the only writer.
--
-- orders.strategy_owner (REQ-ADV-PROC-8): `orders.strategy_id` references
-- the registry, so an order of a catalog strategy or a flatten order is
-- stored without one. Its owner is kept here as plain text, so a restarted
-- engine learns who holds each position from the ledger alone.
CREATE TABLE IF NOT EXISTS engine_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    at           TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN (
                     'start', 'stop', 'start_request', 'stop_request',
                     'crash', 'crash_limit', 'flatten', 'halt')),
    actor        TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    reason       TEXT NOT NULL DEFAULT '',
    run_id       TEXT,
    book_id      TEXT,
    portfolio_id TEXT,
    details_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_engine_events_at ON engine_events (at);

CREATE TRIGGER IF NOT EXISTS engine_events_no_update
BEFORE UPDATE ON engine_events
BEGIN
    SELECT RAISE(ABORT, 'engine_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS engine_events_no_delete
BEFORE DELETE ON engine_events
BEGIN
    SELECT RAISE(ABORT, 'engine_events is append-only');
END;

ALTER TABLE orders ADD COLUMN strategy_owner TEXT;
