-- Versions, the final check and strategy files (REQ-FLOW-VER-1, -3,
-- REQ-FLOW-HONEST-3, -8, -9, -15, REQ-FLOW-SAFE-4).
--
-- draft_revisions.tested_at, trial_at  when this revision was first tested,
--     and when it was put on trial. Such a revision is never thinned out,
--     and a later edit starts a new one instead of joining it.
-- draft_runs.revision  the revision a test ran, so two versions can be
--     compared with their results.
ALTER TABLE draft_revisions ADD COLUMN tested_at TEXT;
ALTER TABLE draft_revisions ADD COLUMN trial_at TEXT;
ALTER TABLE draft_runs ADD COLUMN revision INTEGER;

-- Runs from before: the newest revision that was there when the test started.
UPDATE draft_runs
   SET revision = (SELECT MAX(v.number) FROM draft_revisions v
                    WHERE v.draft_id = draft_runs.draft_id
                      AND v.created_at <= draft_runs.created_at);
UPDATE draft_revisions
   SET tested_at = (SELECT MIN(r.created_at) FROM draft_runs r
                     WHERE r.draft_id = draft_revisions.draft_id
                       AND r.revision = draft_revisions.number);
UPDATE draft_revisions
   SET trial_at = updated_at
 WHERE number = (SELECT MAX(v.number) FROM draft_revisions v
                   JOIN strategy_drafts d ON d.id = v.draft_id
                   JOIN strategies s ON s.id = d.registered_strategy_id
                  WHERE v.draft_id = draft_revisions.draft_id
                    AND v.created_at <= s.created_at);

-- What a strategy file said about its past. earlier_checks counts the looks
-- another person had already had, earlier_unknown is 1 when the file did not
-- prove its count.
ALTER TABLE flow_lineages ADD COLUMN earlier_checks INTEGER NOT NULL DEFAULT 0;
ALTER TABLE flow_lineages ADD COLUMN earlier_unknown INTEGER NOT NULL DEFAULT 0;

-- The final check: one run of one frozen version over the months kept back.
-- It keeps who, why and the answer, never the rules. A run that ended before
-- it showed a figure is "returned" and may be started again. The app allows
-- one that is open or answered per lineage. No foreign key to the draft, on
-- purpose: the record outlives it, like the lineage.
CREATE TABLE IF NOT EXISTS flow_lockbox (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    lineage_id   TEXT NOT NULL REFERENCES flow_lineages(id) ON DELETE CASCADE,
    draft_id     TEXT NOT NULL,
    revision     INTEGER NOT NULL,
    reason       TEXT NOT NULL,
    window_start TEXT NOT NULL,
    window_end   TEXT NOT NULL,
    job_id       TEXT,
    status       TEXT NOT NULL CHECK (status IN ('open', 'answered', 'returned')),
    answer       TEXT CHECK (answer IN ('worse', 'same', 'too_little')),
    answer_json  TEXT,
    opened_at    TEXT NOT NULL,
    answered_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_flow_lockbox_lineage ON flow_lockbox(lineage_id, id);
CREATE INDEX IF NOT EXISTS idx_flow_lockbox_job ON flow_lockbox(job_id);

-- An author said yes to everyone seeing a private list, because a strategy
-- that names it goes on trial. '*' stands for every list of a strategy that
-- was registered before this was asked.
CREATE TABLE IF NOT EXISTS strategy_list_opens (
    strategy_id TEXT NOT NULL,
    universe_id TEXT NOT NULL,
    opened_by   TEXT NOT NULL,
    opened_at   TEXT NOT NULL,
    PRIMARY KEY (strategy_id, universe_id)
);

INSERT OR IGNORE INTO strategy_list_opens (strategy_id, universe_id, opened_by, opened_at)
SELECT id, '*', 'system', created_at FROM strategies;
