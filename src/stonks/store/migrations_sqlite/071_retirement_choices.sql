-- What happens to a retired strategy's positions (REQ-STRAT-XA-2, owner
-- decision STRAT10). When a strategy retires, each portfolio owner whose
-- book holds its positions is asked: sell them at the next run ('exit') or
-- keep holding them ('keep'). Until the owner answers, the tick holds them
-- (no exit, no new orders on those tickers). A reminder goes out once after
-- 3 days.
--
-- retirement_choices  one row per (strategy, portfolio) asked.
--   subscription_id   the follow that held the positions.
--   tickers_json      the tickers it held when asked.
--   reminded_at       when the one reminder went out.
--   choice            NULL while open, then 'exit' or 'keep'.
-- A row is never deleted. It can be answered once and reminded once; the
-- audit_log also records each answer.

CREATE TABLE IF NOT EXISTS retirement_choices (
    id              TEXT PRIMARY KEY,                   -- rc_<hex>
    strategy_id     TEXT NOT NULL,
    portfolio_id    TEXT NOT NULL,
    subscription_id TEXT,
    owner_id        TEXT NOT NULL,
    tickers_json    TEXT NOT NULL DEFAULT '[]',
    asked_at        TEXT NOT NULL,
    reminded_at     TEXT,
    choice          TEXT CHECK (choice IN ('exit', 'keep')),
    answered_at     TEXT,
    answered_by     TEXT,
    CHECK (
        (choice IS NULL AND answered_at IS NULL AND answered_by IS NULL)
        OR (choice IS NOT NULL AND answered_at IS NOT NULL
            AND length(trim(answered_by)) > 0)
    )
);

-- At most one open question per strategy and portfolio.
CREATE UNIQUE INDEX IF NOT EXISTS idx_retirement_choices_open
    ON retirement_choices(strategy_id, portfolio_id) WHERE choice IS NULL;

CREATE INDEX IF NOT EXISTS idx_retirement_choices_owner
    ON retirement_choices(owner_id, choice);

CREATE TRIGGER IF NOT EXISTS retirement_choices_no_delete
BEFORE DELETE ON retirement_choices
BEGIN
    SELECT RAISE(ABORT, 'retirement_choices is append-only');
END;

CREATE TRIGGER IF NOT EXISTS retirement_choices_answer_once
BEFORE UPDATE ON retirement_choices
WHEN OLD.choice IS NOT NULL
  OR (OLD.reminded_at IS NOT NULL AND NEW.reminded_at IS NOT OLD.reminded_at)
  OR NEW.strategy_id IS NOT OLD.strategy_id
  OR NEW.portfolio_id IS NOT OLD.portfolio_id
  OR NEW.subscription_id IS NOT OLD.subscription_id
  OR NEW.owner_id IS NOT OLD.owner_id
  OR NEW.tickers_json IS NOT OLD.tickers_json
  OR NEW.asked_at IS NOT OLD.asked_at
BEGIN
    SELECT RAISE(ABORT, 'a retirement choice is answered once and reminded once');
END;
