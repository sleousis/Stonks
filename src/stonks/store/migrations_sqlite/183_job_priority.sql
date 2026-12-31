-- A job keeps its place in its lane through a restart (REQ-OPS-SCHED-20).
-- `priority` is the rank it was submitted with, the lower one starts first:
-- 0 for trading work (the scheduled price ingest), 1 for everything else
-- (stonks.app.job_lanes).
ALTER TABLE jobs ADD COLUMN priority INTEGER NOT NULL DEFAULT 1;
