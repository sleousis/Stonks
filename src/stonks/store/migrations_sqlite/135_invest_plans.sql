-- Regular investing plans (REQ-LEAD-PLAN-1 to -9, REQ-LEAD-MSG-1 and -2).
--
-- A plan puts a set amount into one portfolio on a schedule. terms_json
-- holds what it does now: the amount, the currency, the cadence, the first
-- date, the target (a fixed mix of tickers with weights, or one followed
-- strategy) and how it runs (on a simulated portfolio, or as reminders).
-- A change writes a new row of invest_plan_versions that applies from the
-- next due date, and the old rows stay as they were.
--
-- invest_plan_dates has one row per due date and plan. Its primary key is
-- what makes each date worked at most once (REQ-LEAD-PLAN-5): a second run
-- finds the row and continues it, never starts it again.
--
-- invest_plan_lines is the list of a date: a ticker, about how many shares
-- and the price they were worked out at. What the person marks as bought
-- (entered_*) is their own record, never a Stonks fill (REQ-LEAD-MSG-2).

CREATE TABLE IF NOT EXISTS invest_plans (
    id           TEXT PRIMARY KEY,                  -- pln_<hex>
    owner_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    portfolio_id TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'ended')),
    version      INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    terms_json   TEXT NOT NULL,
    -- the one next due date the person chose to skip
    skip_date    TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    ended_at     TEXT
);

CREATE INDEX IF NOT EXISTS idx_invest_plans_owner ON invest_plans(owner_id);
CREATE INDEX IF NOT EXISTS idx_invest_plans_portfolio ON invest_plans(portfolio_id);

CREATE TABLE IF NOT EXISTS invest_plan_versions (
    plan_id        TEXT NOT NULL REFERENCES invest_plans(id) ON DELETE CASCADE,
    version        INTEGER NOT NULL,
    owner_id       TEXT NOT NULL,
    terms_json     TEXT NOT NULL,
    -- the first due date this version applies to
    effective_from TEXT NOT NULL,
    changed_by     TEXT NOT NULL,
    changed_at     TEXT NOT NULL,
    PRIMARY KEY (plan_id, version)
);

-- A version is never changed. An erasure may still delete the rows.
CREATE TRIGGER IF NOT EXISTS invest_plan_versions_no_update
BEFORE UPDATE ON invest_plan_versions
BEGIN
    SELECT RAISE(ABORT, 'invest_plan_versions is append-only');
END;

CREATE TABLE IF NOT EXISTS invest_plan_dates (
    plan_id         TEXT NOT NULL REFERENCES invest_plans(id) ON DELETE CASCADE,
    due_date        TEXT NOT NULL,
    owner_id        TEXT NOT NULL,
    version         INTEGER NOT NULL,
    state           TEXT NOT NULL CHECK (state IN
                        ('working', 'bought', 'reminded', 'carried', 'skipped', 'missed')),
    -- why it ended in its state, in plain words
    reason          TEXT,
    -- the day it was worked, and how many trading days after the due date
    work_date       TEXT,
    late_days       INTEGER NOT NULL DEFAULT 0,
    -- the money of the date: the plan's amount and what earlier dates carried
    amount          REAL NOT NULL DEFAULT 0,
    carried_in      REAL NOT NULL DEFAULT 0,
    carried_out     REAL,
    deposit_flow_id INTEGER,
    notified_at     TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    PRIMARY KEY (plan_id, due_date)
);

CREATE INDEX IF NOT EXISTS idx_invest_plan_dates_owner ON invest_plan_dates(owner_id);

CREATE TABLE IF NOT EXISTS invest_plan_lines (
    plan_id         TEXT NOT NULL,
    due_date        TEXT NOT NULL,
    owner_id        TEXT NOT NULL,
    ticker          TEXT NOT NULL,
    -- the open day of the ticker's exchange for this due date
    trade_date      TEXT NOT NULL,
    shares          REAL NOT NULL DEFAULT 0,
    money           REAL NOT NULL DEFAULT 0,
    price           REAL,
    price_date      TEXT,
    -- why the line buys nothing (no_price, below_one_share, above_target)
    reason          TEXT,
    status          TEXT NOT NULL DEFAULT 'open' CHECK (status IN
                        ('open', 'done', 'changed', 'skipped', 'ordered', 'refused')),
    -- what the person typed: their own record, never a Stonks fill
    entered_shares  REAL,
    entered_price   REAL,
    entered_fee     REAL,
    entered_at      TEXT,
    -- a simulated portfolio's order for the line and what it filled
    order_client_id TEXT,
    filled_shares   REAL,
    fill_price      REAL,
    note            TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    PRIMARY KEY (plan_id, due_date, ticker),
    FOREIGN KEY (plan_id, due_date)
        REFERENCES invest_plan_dates(plan_id, due_date) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_invest_plan_lines_owner ON invest_plan_lines(owner_id);
