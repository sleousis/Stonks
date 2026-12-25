-- Versioned FX rates (REQ-BOOKS-FX-8, principle P12).
--
-- A vendor revises a day's rate in place. A plain upsert then moves every
-- past figure that was converted with it. Like the macro versions of
-- migration 025, fx_rates gets a fx_rates_versions twin: the same columns
-- plus known_at, the time Stonks first saw that version (naive UTC).
-- fx_rates stays the latest view.
--
-- Two reads use it (DuckDBLake.get_fx_rates):
--
-- - Books read a day's settled rate: the latest version seen within seven
--   days of that day, else the first one seen. A later revision never
--   moves a past value.
-- - A tax file of a closed year reads the versions known when it was made.
--
-- Existing rows are backfilled stamped with their observation_date: when
-- they were first seen was never recorded.
--
-- A later migration that adds a column to fx_rates must add it here too.

CREATE TABLE fx_rates_versions AS
    SELECT *, CAST(observation_date AS TIMESTAMP) AS known_at
      FROM fx_rates;
ALTER TABLE fx_rates_versions ALTER COLUMN known_at SET NOT NULL;
