-- Live job progress (docs/design/live-progress.md, section 2.7).
--
-- `jobs.progress_json` holds the job's progress tree (the JobProgress
-- document): nested steps with counts, weights, an ETA and the times the
-- console reads. The job runner's writer thread updates it at most twice a
-- second while the job runs, and the final write freezes it.
-- `lab_runs.job_id` links a running lab job to its trial ledger run, so the
-- trials so far can be read while it runs.

ALTER TABLE jobs ADD COLUMN progress_json TEXT;
ALTER TABLE lab_runs ADD COLUMN job_id TEXT;
CREATE INDEX IF NOT EXISTS idx_lab_runs_job ON lab_runs(job_id);
