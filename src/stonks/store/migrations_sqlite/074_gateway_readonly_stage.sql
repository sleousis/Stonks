-- Migration 074 (first merged as a second 072, which the runner skipped on a
-- fresh store because 072_assistant_chat sorts first). The read-only gateway stage and execution history kept for good
-- (owner decisions EXEC4 and EXEC10 of 2026-12-06).
--
-- REQ-EXEC-STAGE-14  a new live stage, gateway_readonly, between sim_paper
--                    and broker_paper: the gateway is connected and account
--                    sync, reconcile and preview run against it, but no
--                    order is sent. SQLite cannot change a CHECK, so
--                    portfolios.live_stage is swapped for a new column and
--                    live_stage_changes and live_gate_days are rebuilt with
--                    their rows, indexes and triggers.
-- REQ-EXEC-ORD-11    orders, fills, kill switch drills and reconcile reports
--                    are never deleted: a trigger refuses it, so no
--                    retention job can prune execution history.

-- ---- portfolios.live_stage ---------------------------------------------------------

DROP TRIGGER IF EXISTS portfolios_live_stage_audited;

ALTER TABLE portfolios ADD COLUMN live_stage_072 TEXT NOT NULL DEFAULT 'sim_paper'
    CHECK (live_stage_072 IN ('sim_paper', 'gateway_readonly', 'broker_paper', 'live_small',
                              'live_scale'));
UPDATE portfolios SET live_stage_072 = live_stage;
ALTER TABLE portfolios DROP COLUMN live_stage;
ALTER TABLE portfolios RENAME COLUMN live_stage_072 TO live_stage;

-- ---- live_stage_changes --------------------------------------------------------------

DROP TRIGGER IF EXISTS live_stage_changes_no_update;
DROP TRIGGER IF EXISTS live_stage_changes_no_delete;
DROP INDEX IF EXISTS idx_live_stage_changes_portfolio;

CREATE TABLE live_stage_changes_072 (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id     TEXT NOT NULL REFERENCES portfolios(id),
    from_stage       TEXT NOT NULL
                     CHECK (from_stage IN ('sim_paper', 'gateway_readonly', 'broker_paper',
                                           'live_small', 'live_scale')),
    to_stage         TEXT NOT NULL
                     CHECK (to_stage IN ('sim_paper', 'gateway_readonly', 'broker_paper',
                                         'live_small', 'live_scale')),
    direction        TEXT NOT NULL CHECK (direction IN ('promote', 'demote')),
    actor            TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    reason           TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    gate_report_json TEXT,
    created_at       TEXT NOT NULL,
    CHECK (from_stage <> to_stage),
    CHECK (direction = 'demote' OR gate_report_json IS NOT NULL)
);

INSERT INTO live_stage_changes_072 (id, portfolio_id, from_stage, to_stage, direction, actor,
                                    reason, gate_report_json, created_at)
SELECT id, portfolio_id, from_stage, to_stage, direction, actor, reason, gate_report_json,
       created_at
FROM live_stage_changes;

DROP TABLE live_stage_changes;
ALTER TABLE live_stage_changes_072 RENAME TO live_stage_changes;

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

CREATE TABLE live_gate_days_072 (
    portfolio_id             TEXT NOT NULL REFERENCES portfolios(id),
    session_date             TEXT NOT NULL,
    stage                    TEXT NOT NULL
                             CHECK (stage IN ('sim_paper', 'gateway_readonly', 'broker_paper',
                                              'live_small', 'live_scale')),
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

INSERT INTO live_gate_days_072 SELECT
    portfolio_id, session_date, stage, orders_sent, orders_filled, orders_rejected,
    orders_refused, stuck_orders, fills, fills_missing_commission, tca_orders, tca_gap_bps,
    live_return, model_return, drift_items, clean, computed_at
FROM live_gate_days;

DROP TABLE live_gate_days;
ALTER TABLE live_gate_days_072 RENAME TO live_gate_days;

-- ---- execution history is never pruned (REQ-EXEC-ORD-11) ---------------------------

CREATE TRIGGER IF NOT EXISTS orders_never_deleted
BEFORE DELETE ON orders
BEGIN
    SELECT RAISE(ABORT, 'orders are execution history and are never deleted');
END;

CREATE TRIGGER IF NOT EXISTS fills_never_deleted
BEFORE DELETE ON fills
BEGIN
    SELECT RAISE(ABORT, 'fills are execution history and are never deleted');
END;

CREATE TRIGGER IF NOT EXISTS kill_switch_drills_never_deleted
BEFORE DELETE ON kill_switch_drills
BEGIN
    SELECT RAISE(ABORT, 'kill switch drills are execution history and are never deleted');
END;

CREATE TRIGGER IF NOT EXISTS reconcile_reports_never_deleted
BEFORE DELETE ON reconcile_reports
BEGIN
    SELECT RAISE(ABORT, 'reconcile reports are execution history and are never deleted');
END;
