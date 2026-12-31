-- two-way: a new column and an index, the version before ignores both.
--
-- When a backfill unit was last fetched in full (docs/backfill.md, "Keeping
-- it current"). `updated_at` also moves on a retry, so it cannot say from
-- which day a refresh has to ask, or how old the data of a phase is.
ALTER TABLE backfill_units ADD COLUMN fetched_at TEXT;
UPDATE backfill_units SET fetched_at = updated_at WHERE status = 'done';
CREATE INDEX IF NOT EXISTS ix_backfill_units_fetched
    ON backfill_units (phase, status, fetched_at);
