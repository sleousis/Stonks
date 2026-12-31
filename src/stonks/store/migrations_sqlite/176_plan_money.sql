-- The money of a regular investing plan (REQ-LEAD-CASH-4, REQ-LEAD-COST-4,
-- REQ-LEAD-BUY-9, REQ-PORT-RULE-5).

-- A date missed because its money was not at the broker asks the person what
-- to do: skip it, invest what arrived, or wait. Nothing happens without an
-- answer, which is the same as skip.
ALTER TABLE invest_plan_dates ADD COLUMN money_choice TEXT CHECK (money_choice IS NULL
    OR money_choice IN ('asked', 'skip', 'invest_what_arrived', 'wait'));

-- What a date was expected to cost when its list was written, in the plan's
-- currency, and what its currency conversions really cost once the broker
-- reported it. The commissions of the buys are on its lines (fill_fee).
ALTER TABLE invest_plan_dates ADD COLUMN planned_fee REAL;
ALTER TABLE invest_plan_dates ADD COLUMN planned_conversion REAL;
ALTER TABLE invest_plan_dates ADD COLUMN conversion_fee REAL;

-- The broker's own recurring plan bought this line: the synced trade it was
-- matched to, so one trade never counts for two lines.
ALTER TABLE invest_plan_lines ADD COLUMN broker_trade_id INTEGER;
CREATE UNIQUE INDEX IF NOT EXISTS idx_invest_plan_lines_broker_trade
    ON invest_plan_lines(broker_trade_id) WHERE broker_trade_id IS NOT NULL;

-- The one broad fund a trader said may be the whole mix of a plan, and what
-- its holdings list said then. Another ticker needs its own yes.
CREATE TABLE IF NOT EXISTS invest_plan_whole_funds (
    plan_id      TEXT NOT NULL REFERENCES invest_plans(id) ON DELETE CASCADE,
    ticker       TEXT NOT NULL,
    owner_id     TEXT NOT NULL,
    names        INTEGER NOT NULL,
    largest      REAL NOT NULL,
    list_as_of   TEXT NOT NULL,
    confirmed_at TEXT NOT NULL,
    PRIMARY KEY (plan_id, ticker)
);
CREATE INDEX IF NOT EXISTS idx_invest_plan_whole_funds_owner ON invest_plan_whole_funds(owner_id);
