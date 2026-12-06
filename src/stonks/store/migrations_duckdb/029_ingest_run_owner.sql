-- Who runs a data update, and when it last made progress
-- (store/ingest_runs.py).
--
-- owner: "<host>:<pid>" of the process that opened the row. A row left
-- 'running' by a process that died (a hard kill, an out-of-memory kill, a
-- native crash) is closed as 'interrupted' at the next start or health
-- sweep. Rows written before this migration have no owner and count as
-- left behind.
-- heartbeat_at: moved by the pipeline at most once a minute while units
-- finish, so the stuck check flags a run that stopped making progress,
-- not one that is merely long.
-- error_detail: the full error with its traceback (admins only), next to
-- the plain error.
ALTER TABLE ingest_runs ADD COLUMN owner VARCHAR;
ALTER TABLE ingest_runs ADD COLUMN heartbeat_at TIMESTAMP;
ALTER TABLE ingest_runs ADD COLUMN error_detail VARCHAR;
