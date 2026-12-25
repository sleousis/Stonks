-- The scheduler writes about 2,500 rows a day, most of them "nothing to
-- do", and the readers looked through every row ever written: the newest
-- runs on Today, the late runs of the health report, the prices job of the
-- tick, and the job metrics. Each of these reads now has its index.
CREATE INDEX IF NOT EXISTS idx_scheduled_runs_time ON scheduled_runs(scheduled_for, started_at);
CREATE INDEX IF NOT EXISTS idx_scheduled_runs_action ON scheduled_runs(action, started_at);

-- The last success of a job, however many idle runs came after it.
CREATE INDEX IF NOT EXISTS idx_scheduled_runs_success ON scheduled_runs(job_name, finished_at)
    WHERE status = 'succeeded';

-- The runs of the few jobs that try again (REQ-OPS-HLT-13): only their
-- detail counts the tries.
CREATE INDEX IF NOT EXISTS idx_scheduled_runs_tries ON scheduled_runs(status, job_name)
    WHERE status = 'succeeded' AND instr(detail_json, '"attempts"') > 0;
