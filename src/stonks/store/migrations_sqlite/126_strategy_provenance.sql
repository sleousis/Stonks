-- Who made a strategy, the code it was registered with, and periodic
-- reviews with an outcome (REQ-STRAT-REG-16, REQ-STRAT-REG-17,
-- REQ-STRAT-MON-5).
--
-- strategies.created_by          a user id, or 'lab', 'studio', 'starter'
--                                 or 'system' when no person is on record.
--                                 A source label may later become the person
--                                 behind it (the owner of the lab job or the
--                                 Studio draft). A person or 'starter' never
--                                 changes.
-- strategies.code_identity_json  the code the strategy was registered with:
--                                 the git sha and package source hash, or the
--                                 sha256 of a code strategy's file. Written
--                                 once, never replaced.
-- strategy_reviews.outcome       passed, watch or retire. Older rows passed.
-- status_changes.kind            gains 'review': a periodic review is logged
--                                 as an intervention.
--
-- SQLite cannot change a CHECK, so status_changes is rebuilt with its rows,
-- ids, index and triggers, as migration 070 did for risk_halts. The
-- strategies_status_audited trigger reads status_changes, so it is dropped
-- first and made again after: a rename refuses a trigger that names a table
-- that is gone. The AUTOINCREMENT counter is kept aside and written back, so
-- an id is never reused.
--
-- two-way: the old version ignores the new columns. It cannot write a
-- 'review' row, and never reads one as anything it knows.

ALTER TABLE strategies ADD COLUMN created_by TEXT;
ALTER TABLE strategies ADD COLUMN code_identity_json TEXT;
ALTER TABLE strategy_reviews ADD COLUMN outcome TEXT NOT NULL DEFAULT 'passed'
    CHECK (outcome IN ('passed', 'watch', 'retire'));

-- ---- status_changes gains 'review' ------------------------------------------
CREATE TEMP TABLE _seq_122 AS SELECT name, seq FROM sqlite_sequence WHERE name = 'status_changes';

DROP TRIGGER IF EXISTS strategies_status_audited;
DROP TRIGGER IF EXISTS status_changes_no_update;
DROP TRIGGER IF EXISTS status_changes_no_delete;
DROP INDEX IF EXISTS idx_status_changes_strategy;

CREATE TABLE status_changes_122 (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id        TEXT,
    kind               TEXT NOT NULL DEFAULT 'status'
                       CHECK (kind IN ('status', 'risk_reset', 'manual_order', 'config',
                                       'review')),
    from_status        TEXT,
    to_status          TEXT,
    actor              TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    reason             TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    override           INTEGER NOT NULL DEFAULT 0 CHECK (override IN (0, 1)),
    golive_passed      INTEGER CHECK (golive_passed IN (0, 1)),
    golive_report_json TEXT,
    created_at         TEXT NOT NULL,
    CHECK (kind <> 'status' OR (strategy_id IS NOT NULL AND to_status IS NOT NULL)),
    CHECK (kind <> 'review' OR strategy_id IS NOT NULL)
);

INSERT INTO status_changes_122 (id, strategy_id, kind, from_status, to_status, actor, reason,
    override, golive_passed, golive_report_json, created_at)
SELECT id, strategy_id, kind, from_status, to_status, actor, reason, override, golive_passed,
    golive_report_json, created_at
FROM status_changes;

DROP TABLE status_changes;
ALTER TABLE status_changes_122 RENAME TO status_changes;

UPDATE sqlite_sequence SET seq = MAX(seq, (SELECT seq FROM _seq_122))
WHERE name = 'status_changes' AND EXISTS (SELECT 1 FROM _seq_122);
INSERT INTO sqlite_sequence (name, seq)
SELECT name, seq FROM _seq_122
WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'status_changes');
DROP TABLE _seq_122;

CREATE INDEX IF NOT EXISTS idx_status_changes_strategy ON status_changes(strategy_id, id);

CREATE TRIGGER IF NOT EXISTS status_changes_no_update
BEFORE UPDATE ON status_changes
BEGIN
    SELECT RAISE(ABORT, 'status_changes is append-only');
END;

CREATE TRIGGER IF NOT EXISTS status_changes_no_delete
BEFORE DELETE ON status_changes
BEGIN
    SELECT RAISE(ABORT, 'status_changes is append-only');
END;

CREATE TRIGGER IF NOT EXISTS strategies_status_audited
BEFORE UPDATE OF status ON strategies
WHEN NEW.status IS NOT OLD.status AND NOT EXISTS (
    SELECT 1 FROM status_changes sc
    WHERE sc.id = (
        SELECT MAX(id) FROM status_changes WHERE strategy_id = NEW.id AND kind = 'status'
    )
      AND sc.from_status = OLD.status
      AND sc.to_status = NEW.status
      AND sc.created_at = NEW.updated_at
)
BEGIN
    SELECT RAISE(ABORT, 'status changes go through StrategyRegistry.set_status (audited)');
END;

-- ---- who made the strategies already registered ----------------------------
-- The person on record first (the author row, then the Studio draft's owner),
-- then the source: the starter set, a Studio draft, a lab run. Anything else
-- stays NULL: nobody is on record.
UPDATE strategies SET created_by = COALESCE(
    (SELECT substr(sc.actor, 6) FROM status_changes sc
     WHERE sc.strategy_id = strategies.id AND sc.kind = 'config'
       AND sc.reason = 'Put on trial' AND sc.actor LIKE 'user:%'
     ORDER BY sc.id LIMIT 1),
    (SELECT d.owner_id FROM strategy_drafts d
     WHERE d.registered_strategy_id = strategies.id AND d.owner_id IS NOT NULL
     ORDER BY d.id LIMIT 1),
    (SELECT 'starter' FROM status_changes sc
     WHERE sc.strategy_id = strategies.id AND sc.kind = 'config'
       AND sc.reason LIKE 'Starter strategy:%' LIMIT 1),
    (SELECT 'studio' FROM strategy_drafts d WHERE d.registered_strategy_id = strategies.id LIMIT 1),
    (SELECT 'lab' FROM status_changes sc
     WHERE sc.strategy_id = strategies.id AND sc.kind = 'status'
       AND sc.from_status IS NULL AND sc.actor = 'lab' LIMIT 1)
)
WHERE created_by IS NULL;

CREATE INDEX IF NOT EXISTS idx_strategies_created_by ON strategies(created_by);

-- A person or the starter set never changes. A source label may become the
-- person behind it, once.
CREATE TRIGGER IF NOT EXISTS strategies_creator_kept
BEFORE UPDATE OF created_by ON strategies
WHEN OLD.created_by IS NOT NULL AND NEW.created_by IS NOT OLD.created_by AND NOT (
    OLD.created_by IN ('lab', 'studio', 'system')
    AND NEW.created_by IS NOT NULL
    AND NEW.created_by NOT IN ('lab', 'studio', 'starter', 'system')
)
BEGIN
    SELECT RAISE(ABORT, 'a strategy keeps the person who made it');
END;

CREATE TRIGGER IF NOT EXISTS strategies_code_identity_kept
BEFORE UPDATE OF code_identity_json ON strategies
WHEN OLD.code_identity_json IS NOT NULL
    AND NEW.code_identity_json IS NOT OLD.code_identity_json
BEGIN
    SELECT RAISE(ABORT, 'a strategy keeps the code identity it was registered with');
END;
