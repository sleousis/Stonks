-- Compare backtests of a draft and lab runs (REQ-STRAT-STUDIO-25, REQ-LAB-UI-7).
--
-- draft_runs links each backtest and lab run job to the Studio draft it
-- tested. Jobs are deleted after [api] job_retention_days, so this table,
-- not the jobs, keeps how often a draft was tried (P2). Rows go with their
-- draft. No foreign key to jobs, on purpose.
--
-- lab_run_results keeps what a finished lab run found: the robustness
-- test results, the benchmark comparison and the two curves over the
-- validation window (thinned), as one JSON document. A run has one result
-- and it never changes. Runs from before this migration have none.

CREATE TABLE IF NOT EXISTS draft_runs (
    job_id     TEXT PRIMARY KEY,
    draft_id   TEXT NOT NULL REFERENCES strategy_drafts(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL CHECK (kind IN ('backtest', 'lab_run')),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_draft_runs_draft ON draft_runs(draft_id, kind, created_at);

CREATE TABLE IF NOT EXISTS lab_run_results (
    run_id      TEXT PRIMARY KEY REFERENCES lab_runs(id) ON DELETE CASCADE,
    result_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS lab_run_results_no_update
BEFORE UPDATE ON lab_run_results
BEGIN
    SELECT RAISE(ABORT, 'a lab run result never changes');
END;
