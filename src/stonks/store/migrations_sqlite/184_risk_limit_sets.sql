-- The risk limits a trading run applied, each set once (REQ-PORT-RULE-21).
--
-- Every book of every run kept its whole set of limits, tens of kilobytes
-- that rarely change from one day to the next. A run now names its set by
-- the hash of it. Runs from before keep theirs in their own summary.
-- two-way: the old version shows a run written since without its limits.

CREATE TABLE IF NOT EXISTS risk_limit_sets (
    hash        TEXT PRIMARY KEY,   -- SHA-256 of limits_json
    limits_json TEXT NOT NULL,
    created_at  TEXT NOT NULL       -- ISO-8601 UTC
);

CREATE TRIGGER IF NOT EXISTS risk_limit_sets_no_update
BEFORE UPDATE ON risk_limit_sets
BEGIN
    SELECT RAISE(ABORT, 'the limits a run applied are never changed');
END;

CREATE TRIGGER IF NOT EXISTS risk_limit_sets_no_delete
BEFORE DELETE ON risk_limit_sets
BEGIN
    SELECT RAISE(ABORT, 'the limits a run applied are never deleted');
END;
