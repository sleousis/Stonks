-- The backfill's in-flight guard (docs/backfill.md, "If the process crashes").
--
-- `in_flight_at` is set just before a unit's rows are written to the lake
-- and cleared once the write returns. A native crash (the process dies with
-- no Python exception) leaves it set, so the next run knows which units were
-- being written. `crashes` counts those runs: after one the unit is written
-- on its own, after two it is marked failed and the run moves past it.
-- `stonks ingest backfill retry` resets the count.

ALTER TABLE backfill_units ADD COLUMN in_flight_at TEXT;
ALTER TABLE backfill_units ADD COLUMN crashes INTEGER NOT NULL DEFAULT 0;
