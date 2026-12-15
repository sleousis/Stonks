-- Fair counting and the practice end (REQ-FLOW-HONEST-2, -3, -4, -7, -15,
-- -16, -17, REQ-FLOW-MIG-5).
--
-- flow_lineages is one person's strategy with its copies and versions. It
-- keeps no content, only hashes of what the rules mean, so it stays when the
-- draft is deleted. No foreign key to the draft, on purpose.
--   practice_end  the last day its tests may read. NULL: not fixed yet (a
--                 draft from before this migration, or the lockbox is off).
--                 The app fixes it at the first use.
--   seen_until    the last day any test of it read. Later than practice_end
--                 for a strategy tested before practice ends existed.
--
-- flow_looks is one performance result shown, per distinct test (look_key).
-- flow_look_runs is every run of it: a run that failed or was stopped before
-- it showed a figure is "returned", and a look with no open or shown run
-- does not count.
CREATE TABLE IF NOT EXISTS flow_lineages (
    id                TEXT PRIMARY KEY,
    owner_id          TEXT,
    practice_end      TEXT,
    seen_until        TEXT,
    lockbox_opened_at TEXT,
    merged_into       TEXT REFERENCES flow_lineages(id),
    created_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_flow_lineages_owner ON flow_lineages(owner_id);

CREATE TABLE IF NOT EXISTS flow_lineage_meanings (
    lineage_id TEXT NOT NULL REFERENCES flow_lineages(id) ON DELETE CASCADE,
    meaning    TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (lineage_id, meaning)
);

CREATE INDEX IF NOT EXISTS idx_flow_lineage_meanings ON flow_lineage_meanings(meaning);

CREATE TABLE IF NOT EXISTS flow_looks (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    lineage_id       TEXT NOT NULL REFERENCES flow_lineages(id) ON DELETE CASCADE,
    look_key         TEXT NOT NULL,
    meaning          TEXT,
    kind             TEXT NOT NULL,
    window_start     TEXT,
    window_end       TEXT,
    n_trials         INTEGER NOT NULL DEFAULT 1,
    data_fingerprint TEXT,
    returns          BLOB,                      -- zlib float32, daily
    returns_per_year REAL,
    created_at       TEXT NOT NULL,
    UNIQUE (lineage_id, look_key)
);

CREATE TABLE IF NOT EXISTS flow_look_runs (
    look_id      INTEGER NOT NULL REFERENCES flow_looks(id) ON DELETE CASCADE,
    run_key      TEXT NOT NULL,                 -- the job's id, else a random one
    status       TEXT NOT NULL CHECK (status IN ('open', 'shown', 'returned')),
    data_changed INTEGER NOT NULL DEFAULT 0,
    started_at   TEXT NOT NULL,
    settled_at   TEXT,
    PRIMARY KEY (look_id, run_key)
);

CREATE INDEX IF NOT EXISTS idx_flow_look_runs_status ON flow_look_runs(status);

CREATE TABLE IF NOT EXISTS flow_practice_moves (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    lineage_id TEXT NOT NULL REFERENCES flow_lineages(id) ON DELETE CASCADE,
    from_day   TEXT,
    to_day     TEXT NOT NULL,
    moved_by   TEXT,
    moved_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_flow_practice_moves ON flow_practice_moves(lineage_id, id);

CREATE TRIGGER IF NOT EXISTS flow_practice_moves_no_update
BEFORE UPDATE ON flow_practice_moves
WHEN NEW.from_day IS NOT OLD.from_day OR NEW.to_day IS NOT OLD.to_day
  OR NEW.moved_at IS NOT OLD.moved_at OR NEW.moved_by IS NOT OLD.moved_by
BEGIN
    SELECT RAISE(ABORT, 'a practice end move never changes');
END;

CREATE TRIGGER IF NOT EXISTS flow_lineages_practice_end_forward
BEFORE UPDATE OF practice_end ON flow_lineages
WHEN OLD.practice_end IS NOT NULL
 AND (NEW.practice_end IS NULL OR NEW.practice_end < OLD.practice_end)
BEGIN
    SELECT RAISE(ABORT, 'a practice end only moves forward');
END;

ALTER TABLE strategy_drafts ADD COLUMN lineage_id TEXT;

-- A robustness test with no question to answer (REQ-FLOW-HONEST-17).
ALTER TABLE survival_reports ADD COLUMN not_needed INTEGER NOT NULL DEFAULT 0;

-- ---- drafts from before: one lineage each, their runs as looks -------------
UPDATE strategy_drafts SET lineage_id = 'lin_' || lower(hex(randomblob(8)))
 WHERE kind = 'rule' AND lineage_id IS NULL;

INSERT INTO flow_lineages (id, owner_id, created_at)
SELECT lineage_id, owner_id, created_at FROM strategy_drafts WHERE lineage_id IS NOT NULL;

-- A run whose job is gone may have read up to the day it ran.
INSERT INTO flow_looks (lineage_id, look_key, kind, window_start, window_end, created_at)
SELECT d.lineage_id, 'before:' || r.job_id, r.kind,
       COALESCE(json_extract(j.params_json, '$.start'),
                json_extract(j.params_json, '$.request.start')),
       COALESCE(json_extract(j.params_json, '$.end'),
                json_extract(j.params_json, '$.request.end'),
                substr(r.created_at, 1, 10)),
       r.created_at
  FROM draft_runs r
  JOIN strategy_drafts d ON d.id = r.draft_id AND d.lineage_id IS NOT NULL
  LEFT JOIN jobs j ON j.id = r.job_id
 WHERE j.id IS NULL OR j.status = 'succeeded'
    OR EXISTS (SELECT 1 FROM lab_runs l JOIN lab_trials t ON t.run_id = l.id
                WHERE l.job_id = r.job_id AND t.status = 'ok');

INSERT INTO flow_look_runs (look_id, run_key, status, started_at, settled_at)
SELECT id, substr(look_key, 8), 'shown', created_at, created_at
  FROM flow_looks WHERE look_key LIKE 'before:%';

UPDATE flow_lineages
   SET seen_until = (SELECT MAX(substr(k.window_end, 1, 10)) FROM flow_looks k
                      WHERE k.lineage_id = flow_lineages.id);
