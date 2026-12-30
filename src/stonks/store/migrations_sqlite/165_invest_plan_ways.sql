-- one-way: how a stored plan acts is written in a new form older code cannot read.
-- How a plan acts, and what can happen between its list and its purchase
-- (REQ-LEAD-PLAN-3, -11, -12, REQ-LEAD-MSG-3, REQ-LEAD-EASE-3).
--
-- A plan acts in one of three ways (acts in its terms: remind, ask, auto)
-- on paper or at the portfolio's broker (book in its terms). The terms
-- written before had runs_as instead.

DROP TRIGGER IF EXISTS invest_plan_versions_no_update;
UPDATE invest_plans SET terms_json = json_remove(json_set(terms_json, '$.acts',
    CASE json_extract(terms_json, '$.runs_as') WHEN 'simulated' THEN 'auto' ELSE 'remind' END,
    '$.book', 'paper'),
    '$.runs_as') WHERE json_extract(terms_json, '$.runs_as') IS NOT NULL;
UPDATE invest_plan_versions SET terms_json = json_remove(json_set(terms_json, '$.acts',
    CASE json_extract(terms_json, '$.runs_as') WHEN 'simulated' THEN 'auto' ELSE 'remind' END,
    '$.book', 'paper'),
    '$.runs_as') WHERE json_extract(terms_json, '$.runs_as') IS NOT NULL;
CREATE TRIGGER IF NOT EXISTS invest_plan_versions_no_update
BEFORE UPDATE ON invest_plan_versions
BEGIN
    SELECT RAISE(ABORT, 'invest_plan_versions is append-only');
END;

-- Whose money a date used, so paper and real holdings are never added up:
-- own (your own broker, by hand), paper, broker_paper or real.
ALTER TABLE invest_plan_dates ADD COLUMN book TEXT NOT NULL DEFAULT 'own'
    CHECK (book IN ('own', 'paper', 'broker_paper', 'real'));
-- Ask me first: waiting for the person's yes, or what they said.
ALTER TABLE invest_plan_dates ADD COLUMN answer TEXT
    CHECK (answer IS NULL OR answer IN ('waiting', 'approved', 'declined'));
ALTER TABLE invest_plan_dates ADD COLUMN answered_at TEXT;
-- An unanswered list is repeated once, never again.
ALTER TABLE invest_plan_dates ADD COLUMN repeated_at TEXT;
UPDATE invest_plan_dates SET book = 'paper' WHERE EXISTS (
    SELECT 1 FROM invest_plan_versions v WHERE v.plan_id = invest_plan_dates.plan_id
    AND v.version = invest_plan_dates.version
    AND json_extract(v.terms_json, '$.acts') != 'remind');

-- The money kept for a ticker the date could not buy (stopped or without a
-- price). It is never spread over the other tickers.
ALTER TABLE invest_plan_lines ADD COLUMN held_back REAL NOT NULL DEFAULT 0;
-- What filled cost in fees, in the plan's currency.
ALTER TABLE invest_plan_lines ADD COLUMN fill_fee REAL;
-- The order ticket of a date at a broker.
ALTER TABLE invest_plan_lines ADD COLUMN ticket_id TEXT;
-- Splits after the line: the day its shares are counted in, how many of
-- today's shares one share of the line is, and what an open list said
-- before the split changed it.
ALTER TABLE invest_plan_lines ADD COLUMN basis_date TEXT;
ALTER TABLE invest_plan_lines ADD COLUMN split_factor REAL NOT NULL DEFAULT 1;
ALTER TABLE invest_plan_lines ADD COLUMN listed_shares REAL;
ALTER TABLE invest_plan_lines ADD COLUMN listed_price REAL;
-- What was bought counts from the day it was bought, a list from its price.
UPDATE invest_plan_lines SET basis_date = COALESCE(
    CASE WHEN status IN ('done', 'changed') THEN substr(entered_at, 1, 10)
         WHEN status = 'ordered' THEN (SELECT d.work_date FROM invest_plan_dates d
              WHERE d.plan_id = invest_plan_lines.plan_id
              AND d.due_date = invest_plan_lines.due_date) END,
    price_date, trade_date);

-- A ticker the plan stopped buying, why, and when it could be bought again.
CREATE TABLE IF NOT EXISTS invest_plan_stops (
    plan_id    TEXT NOT NULL REFERENCES invest_plans(id) ON DELETE CASCADE,
    ticker     TEXT NOT NULL,
    since      TEXT NOT NULL,
    owner_id   TEXT NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('delisted', 'merged', 'suspended', 'not_buyable')),
    reason     TEXT NOT NULL,
    told_at    TEXT,
    cleared_at TEXT,
    PRIMARY KEY (plan_id, ticker, since)
);
CREATE INDEX IF NOT EXISTS idx_invest_plan_stops_owner ON invest_plan_stops(owner_id);

-- The sessions a fixed mix plan held its mix on paper. The first gate into
-- real money counts them, as it counts the paper days of a follow.
CREATE TABLE IF NOT EXISTS invest_plan_paper_days (
    plan_id  TEXT NOT NULL REFERENCES invest_plans(id) ON DELETE CASCADE,
    day      TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    PRIMARY KEY (plan_id, day)
);
CREATE INDEX IF NOT EXISTS idx_invest_plan_paper_days_owner ON invest_plan_paper_days(owner_id);

-- A change to a real-money plan that an API token, MCP or the assistant
-- proposed. It does nothing until the person applies it in the app.
CREATE TABLE IF NOT EXISTS invest_plan_drafts (
    id          TEXT PRIMARY KEY,                    -- pld_<hex>
    plan_id     TEXT NOT NULL REFERENCES invest_plans(id) ON DELETE CASCADE,
    owner_id    TEXT NOT NULL,
    action      TEXT NOT NULL CHECK (action IN ('change', 'pause', 'resume', 'skip', 'end')),
    terms_json  TEXT,
    status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'applied', 'discarded')),
    created_by  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    decided_at  TEXT,
    CHECK (action <> 'change' OR terms_json IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_invest_plan_drafts_plan ON invest_plan_drafts(plan_id, status);
CREATE INDEX IF NOT EXISTS idx_invest_plan_drafts_owner ON invest_plan_drafts(owner_id);
