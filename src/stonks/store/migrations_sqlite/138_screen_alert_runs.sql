-- Screen alert runs (REQ-UNIV-SALRT-10, REQ-NOTIF-SCREEN-9). Additive and
-- two-way: the old version ignores the columns.
--
-- last_run_at: when the alert last ran, whether it found names or failed.
-- failures: the runs in a row that failed. The third one tells the owner
-- once in the feed. A run that works sets it back to 0.
ALTER TABLE screen_alerts ADD COLUMN last_run_at TEXT;
ALTER TABLE screen_alerts ADD COLUMN failures INTEGER NOT NULL DEFAULT 0;
