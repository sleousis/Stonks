-- A job a server stop cut off reads as its own state (REQ-API-JOBS-10).
--
-- jobs.interrupted_at: when recovery closed the row because the process
-- that ran (or queued) it was gone. The row stays 'failed' with this mark,
-- and every read shows it as 'interrupted'. The status CHECK of the table is
-- unchanged, like held_at and parked_at, so no table rebuild is needed and
-- an older release still reads the row as failed.
--
-- two-way: only fills the new column.

ALTER TABLE jobs ADD COLUMN interrupted_at TEXT;

UPDATE jobs SET interrupted_at = COALESCE(finished_at, created_at)
 WHERE status = 'failed' AND error LIKE 'interrupted:%';
