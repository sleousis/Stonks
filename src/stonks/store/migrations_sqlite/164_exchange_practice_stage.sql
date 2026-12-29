-- The practice stage of an exchange with no test account
-- (REQ-LEAD-COIN-18, REQ-EXEC-STAGE-1, -2 and -14, owner decision LEAD24).
--
-- A new live stage, exchange_practice, takes the place of broker_paper at an
-- exchange that has no test account. SQLite cannot change a CHECK, so
-- portfolios.live_stage is swapped for a new column and live_stage_changes
-- and live_gate_days are rebuilt with their rows, indexes and triggers.
--
-- practice_books: one row each time a portfolio enters the practice stage,
-- with the cash it starts from.
--
-- practice_orders: the orders of that book, filled inside Stonks from the
-- exchange's live quotes. No row ever reached the exchange. Their fills are
-- in the ledger too, and what the portfolio owns at the exchange leaves
-- them out.
--
-- exchange_order_checks: what the exchange said when an order type was sent
-- in its check-only mode. Nothing trades there. Rows are never changed.
--
-- two-way: the swapped column and the rebuilt tables keep every value.

-- ---- portfolios.live_stage ---------------------------------------------------------

DROP TRIGGER IF EXISTS portfolios_live_stage_audited;

ALTER TABLE portfolios ADD COLUMN live_stage_164 TEXT NOT NULL DEFAULT 'sim_paper'
    CHECK (live_stage_164 IN ('sim_paper', 'gateway_readonly', 'broker_paper',
                              'exchange_practice', 'live_small', 'live_scale'));
UPDATE portfolios SET live_stage_164 = live_stage;
ALTER TABLE portfolios DROP COLUMN live_stage;
ALTER TABLE portfolios RENAME COLUMN live_stage_164 TO live_stage;

-- ---- live_stage_changes --------------------------------------------------------------

DROP TRIGGER IF EXISTS live_stage_changes_no_update;
DROP TRIGGER IF EXISTS live_stage_changes_no_delete;
DROP INDEX IF EXISTS idx_live_stage_changes_portfolio;

CREATE TABLE live_stage_changes_164 (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id     TEXT NOT NULL REFERENCES portfolios(id),
    from_stage       TEXT NOT NULL
                     CHECK (from_stage IN ('sim_paper', 'gateway_readonly', 'broker_paper',
                                           'exchange_practice', 'live_small', 'live_scale')),
    to_stage         TEXT NOT NULL
                     CHECK (to_stage IN ('sim_paper', 'gateway_readonly', 'broker_paper',
                                         'exchange_practice', 'live_small', 'live_scale')),
    direction        TEXT NOT NULL CHECK (direction IN ('promote', 'demote')),
    actor            TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    reason           TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    gate_report_json TEXT,
    created_at       TEXT NOT NULL,
    CHECK (from_stage <> to_stage),
    CHECK (direction = 'demote' OR gate_report_json IS NOT NULL)
);

INSERT INTO live_stage_changes_164 (id, portfolio_id, from_stage, to_stage, direction, actor,
                                    reason, gate_report_json, created_at)
SELECT id, portfolio_id, from_stage, to_stage, direction, actor, reason, gate_report_json,
       created_at
FROM live_stage_changes;

DROP TABLE live_stage_changes;
ALTER TABLE live_stage_changes_164 RENAME TO live_stage_changes;

CREATE INDEX IF NOT EXISTS idx_live_stage_changes_portfolio
    ON live_stage_changes(portfolio_id, id);

CREATE TRIGGER IF NOT EXISTS live_stage_changes_no_update
BEFORE UPDATE ON live_stage_changes
BEGIN
    SELECT RAISE(ABORT, 'live_stage_changes is append-only');
END;

CREATE TRIGGER IF NOT EXISTS live_stage_changes_no_delete
BEFORE DELETE ON live_stage_changes
BEGIN
    SELECT RAISE(ABORT, 'live_stage_changes is append-only');
END;

CREATE TRIGGER IF NOT EXISTS portfolios_live_stage_audited
BEFORE UPDATE OF live_stage ON portfolios
WHEN NEW.live_stage IS NOT OLD.live_stage AND NOT EXISTS (
    SELECT 1 FROM live_stage_changes c
    WHERE c.id = (SELECT MAX(id) FROM live_stage_changes WHERE portfolio_id = NEW.id)
      AND c.from_stage = OLD.live_stage
      AND c.to_stage = NEW.live_stage
)
BEGIN
    SELECT RAISE(ABORT, 'a live stage change needs a live_stage_changes row');
END;

-- ---- live_gate_days ------------------------------------------------------------------

CREATE TABLE live_gate_days_164 (
    portfolio_id             TEXT NOT NULL REFERENCES portfolios(id),
    session_date             TEXT NOT NULL,
    stage                    TEXT NOT NULL
                             CHECK (stage IN ('sim_paper', 'gateway_readonly', 'broker_paper',
                                              'exchange_practice', 'live_small', 'live_scale')),
    orders_sent              INTEGER NOT NULL DEFAULT 0 CHECK (orders_sent >= 0),
    orders_filled            INTEGER NOT NULL DEFAULT 0 CHECK (orders_filled >= 0),
    orders_rejected          INTEGER NOT NULL DEFAULT 0 CHECK (orders_rejected >= 0),
    orders_refused           INTEGER NOT NULL DEFAULT 0 CHECK (orders_refused >= 0),
    stuck_orders             INTEGER NOT NULL DEFAULT 0 CHECK (stuck_orders >= 0),
    fills                    INTEGER NOT NULL DEFAULT 0 CHECK (fills >= 0),
    fills_missing_commission INTEGER NOT NULL DEFAULT 0 CHECK (fills_missing_commission >= 0),
    tca_orders               INTEGER NOT NULL DEFAULT 0 CHECK (tca_orders >= 0),
    tca_gap_bps              REAL,
    live_return              REAL,
    model_return             REAL,
    drift_items              INTEGER CHECK (drift_items IS NULL OR drift_items >= 0),
    clean                    INTEGER NOT NULL CHECK (clean IN (0, 1)),
    computed_at              TEXT NOT NULL,
    PRIMARY KEY (portfolio_id, session_date)
);

INSERT INTO live_gate_days_164 SELECT
    portfolio_id, session_date, stage, orders_sent, orders_filled, orders_rejected,
    orders_refused, stuck_orders, fills, fills_missing_commission, tca_orders, tca_gap_bps,
    live_return, model_return, drift_items, clean, computed_at
FROM live_gate_days;

DROP TABLE live_gate_days;
ALTER TABLE live_gate_days_164 RENAME TO live_gate_days;

-- ---- the practice book -----------------------------------------------------------------

CREATE TABLE IF NOT EXISTS practice_books (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id    TEXT NOT NULL REFERENCES portfolios(id),
    stage_change_id INTEGER NOT NULL UNIQUE REFERENCES live_stage_changes(id),
    currency        TEXT NOT NULL,
    start_cash      REAL NOT NULL CHECK (start_cash > 0),
    started_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS practice_orders (
    client_id     TEXT PRIMARY KEY,
    book_id       INTEGER NOT NULL REFERENCES practice_books(id),
    portfolio_id  TEXT NOT NULL REFERENCES portfolios(id),
    ticker        TEXT NOT NULL,
    side          TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    order_type    TEXT NOT NULL CHECK (order_type IN ('market', 'limit')),
    quantity      REAL NOT NULL CHECK (quantity > 0),
    limit_price   REAL,
    maker_rate    REAL NOT NULL,                      -- the fee if it rests first
    placed_at     TEXT NOT NULL,
    expires_at    TEXT,
    status        TEXT NOT NULL CHECK (status IN ('open', 'filled', 'cancelled', 'expired')),
    price         REAL,
    fee           REAL NOT NULL DEFAULT 0,
    done_at       TEXT,
    CHECK (status <> 'filled' OR price IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_practice_orders_book ON practice_orders (book_id, status);
CREATE INDEX IF NOT EXISTS idx_practice_orders_portfolio ON practice_orders (portfolio_id);

CREATE TRIGGER IF NOT EXISTS practice_orders_never_deleted
BEFORE DELETE ON practice_orders
BEGIN
    SELECT RAISE(ABORT, 'practice orders are execution history and are never deleted');
END;

CREATE TRIGGER IF NOT EXISTS practice_orders_done_is_final
BEFORE UPDATE ON practice_orders WHEN OLD.status <> 'open'
BEGIN
    SELECT RAISE(ABORT, 'a finished practice order never changes');
END;

-- ---- the exchange's check-only mode ------------------------------------------------------

CREATE TABLE IF NOT EXISTS exchange_order_checks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id TEXT NOT NULL REFERENCES portfolios(id),
    order_type   TEXT NOT NULL CHECK (order_type IN ('market', 'limit')),
    ticker       TEXT NOT NULL,
    quantity     REAL NOT NULL,
    passed       INTEGER NOT NULL CHECK (passed IN (0, 1)),
    detail       TEXT NOT NULL,
    checked_at   TEXT NOT NULL,
    checked_by   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_exchange_order_checks
    ON exchange_order_checks (portfolio_id, order_type, id);

CREATE TRIGGER IF NOT EXISTS exchange_order_checks_no_update
BEFORE UPDATE ON exchange_order_checks
BEGIN
    SELECT RAISE(ABORT, 'exchange_order_checks is append-only');
END;

CREATE TRIGGER IF NOT EXISTS exchange_order_checks_no_delete
BEFORE DELETE ON exchange_order_checks
BEGIN
    SELECT RAISE(ABORT, 'exchange_order_checks is append-only');
END;
