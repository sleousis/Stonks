-- When a job last made progress (P49): the health report flags a lab job
-- that runs with no progress for a while. A trigger keeps it, so every
-- writer of `progress` (the in-process runner, the lab workers) is covered:
-- it moves when the job starts running or its progress or message changes,
-- never on the same progress written again or on a heartbeat.

ALTER TABLE jobs ADD COLUMN progress_at TEXT;

CREATE TRIGGER IF NOT EXISTS jobs_progress_at
AFTER UPDATE OF status, progress, progress_message ON jobs
WHEN NEW.status = 'running'
 AND (OLD.status IS NOT 'running'
      OR NEW.progress IS NOT OLD.progress
      OR NEW.progress_message IS NOT OLD.progress_message)
BEGIN
    UPDATE jobs
       SET progress_at = strftime('%Y-%m-%dT%H:%M:%f000+00:00', 'now')
     WHERE rowid = NEW.rowid;
END;
