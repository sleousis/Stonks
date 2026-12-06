-- Indexes for the backfill status and crash recovery (P49).
--
-- The status grouped all of backfill_units by phase and status and read
-- `calls` and `rows` from each table row: on 671,107 units that touched
-- the whole 117 MB file on every poll, and on a busy disk a poll took
-- minutes. A covering index answers it from the index alone.
--
-- Crash recovery and the in-flight list looked for `in_flight_at IS NOT
-- NULL` with a full scan. Almost no unit is in flight, so a partial index
-- holds only those few rows.

CREATE INDEX IF NOT EXISTS ix_backfill_units_summary
    ON backfill_units (phase, status, calls, rows);

CREATE INDEX IF NOT EXISTS ix_backfill_units_in_flight
    ON backfill_units (phase, unit_key) WHERE in_flight_at IS NOT NULL;
