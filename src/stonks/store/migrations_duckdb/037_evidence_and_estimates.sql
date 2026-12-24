-- two-way: the version before ignores the new columns and tables.
-- Evidence grades on statement versions and stored analyst estimates
-- (REQ-LEAD-HIST-1, -5 and -6, principle P12).
--
-- evidence_grade says how far a statement version can be trusted
-- (store/evidence.py): as_filed (read from the filing itself), seen_live
-- (stored within 7 days of its filing date), loaded_later (stored later,
-- so it may hold corrected values) or date_assumed (no filing date).
-- Each upsert writes it on the new version.
--
-- Existing versions are graded from their dates. Migration 018 stamped
-- the rows it backfilled with their filing date, so nobody knows when they
-- were really seen: those count as loaded later. The grade is left out of
-- the lab's data fingerprint, so old runs still verify.
ALTER TABLE income_statement_versions ADD COLUMN evidence_grade VARCHAR;
ALTER TABLE balance_sheet_versions ADD COLUMN evidence_grade VARCHAR;
ALTER TABLE cash_flow_statement_versions ADD COLUMN evidence_grade VARCHAR;

UPDATE income_statement_versions SET evidence_grade = CASE
    WHEN filing_date IS NULL THEN 'date_assumed'
    WHEN known_at = CAST(filing_date AS TIMESTAMP) THEN 'loaded_later'
    WHEN CAST(known_at AS DATE) <= filing_date + INTERVAL 7 DAY THEN 'seen_live'
    ELSE 'loaded_later' END;
UPDATE balance_sheet_versions SET evidence_grade = CASE
    WHEN filing_date IS NULL THEN 'date_assumed'
    WHEN known_at = CAST(filing_date AS TIMESTAMP) THEN 'loaded_later'
    WHEN CAST(known_at AS DATE) <= filing_date + INTERVAL 7 DAY THEN 'seen_live'
    ELSE 'loaded_later' END;
UPDATE cash_flow_statement_versions SET evidence_grade = CASE
    WHEN filing_date IS NULL THEN 'date_assumed'
    WHEN known_at = CAST(filing_date AS TIMESTAMP) THEN 'loaded_later'
    WHEN CAST(known_at AS DATE) <= filing_date + INTERVAL 7 DAY THEN 'seen_live'
    ELSE 'loaded_later' END;

-- analyst_forecasts is updated in place, so each refresh lost the estimates
-- before it. analyst_forecasts_versions keeps every refresh that changed a
-- row, stamped known_at, the time Stonks first saw it (naive UTC). Unlike
-- statements, estimates are never filed: a decision reads only versions
-- seen by then, so an estimate factor has no value before the first one.
-- Existing rows are not backfilled: nobody knows when they were seen.
CREATE TABLE analyst_forecasts_versions AS
    SELECT *, CAST(NULL AS TIMESTAMP) AS known_at FROM analyst_forecasts WHERE FALSE;
ALTER TABLE analyst_forecasts_versions ALTER COLUMN known_at SET NOT NULL;

-- estimate_refreshes: when Stonks last asked the vendor for a ticker's
-- estimates (REQ-LEAD-HIST-6). A refresh that changes nothing adds no
-- version, so the versions alone cannot say when a name was last asked.
-- The weekly refresh takes the names asked longest ago first.
CREATE TABLE estimate_refreshes (
    ticker       VARCHAR   PRIMARY KEY,
    refreshed_at TIMESTAMP NOT NULL
);
