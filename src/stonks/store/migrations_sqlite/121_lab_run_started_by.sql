-- REQ-LAB-LEDG-10: who or what started each lab run, written once when the
-- run is pre-registered. "user:<user id>" for a person's job, "cli" for the
-- shell, "scheduler" for a job nobody owns, "assistant:<session id>" for an
-- assistant research session and "worker:<worker id>" for a lab worker's
-- job with no owner. NULL for runs recorded before this column.
ALTER TABLE lab_runs ADD COLUMN started_by TEXT;
