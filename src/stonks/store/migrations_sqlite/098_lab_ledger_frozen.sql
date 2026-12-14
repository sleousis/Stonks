-- REQ-LAB-LEDG-9 (P2): a lab run and its trials are fixed once the run has
-- its verdict. No role, job or raw SQL can edit or delete them after that.
-- Before the verdict the runner still replaces trials, stores seeds and
-- beats its heartbeat, and the reaper closes a run left open. Adding rows
-- stays allowed, so a worker's synced ledger can still land.
CREATE TRIGGER IF NOT EXISTS lab_runs_frozen_update
BEFORE UPDATE ON lab_runs
WHEN OLD.verdict IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'lab_runs is append-only after the verdict');
END;

CREATE TRIGGER IF NOT EXISTS lab_runs_frozen_delete
BEFORE DELETE ON lab_runs
WHEN OLD.verdict IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'lab_runs is append-only after the verdict');
END;

CREATE TRIGGER IF NOT EXISTS lab_trials_frozen_update
BEFORE UPDATE ON lab_trials
WHEN EXISTS (SELECT 1 FROM lab_runs WHERE id = OLD.run_id AND verdict IS NOT NULL)
BEGIN
    SELECT RAISE(ABORT, 'lab_trials is append-only after the verdict');
END;

CREATE TRIGGER IF NOT EXISTS lab_trials_frozen_delete
BEFORE DELETE ON lab_trials
WHEN EXISTS (SELECT 1 FROM lab_runs WHERE id = OLD.run_id AND verdict IS NOT NULL)
BEGIN
    SELECT RAISE(ABORT, 'lab_trials is append-only after the verdict');
END;
