-- Statement figures as filed, point in time (REQ-LEAD-HIST-8, P12).
--
-- filed_fact_versions: one row per version of one figure a company filed
-- (one element, unit and period). The first version is the figure as first
-- filed. A later filing that reports another value is a correction and a
-- new row, with its own accession number and known_at. A filing that
-- repeats the current value adds no row.
--
-- line_item is the domain name (revenue, total_assets, ...). concept is
-- the reporting element qualified by its taxonomy (us-gaap:Assets). unit
-- is as filed (USD, USD/shares, shares). value is as filed, in that unit
-- and sign. period_start is NULL for a figure at one instant.
--
-- known_at (naive UTC) is the filing's acceptance time, or midnight of the
-- day after the filing date when that time is not known. known_at_basis
-- says which: 'acceptance' or 'filing_date'. A decision reads only rows
-- with known_at at or before it.
--
-- natural_key: period_start is nullable and DuckDB unique keys treat NULLs
-- as distinct, so the key is md5 over (issuer_cik, concept, unit,
-- period_start, period_end, accession_number), each part 'v' || value or
-- 'n' for NULL. It MUST match _FILED_FACT_NATURAL_KEY_SQL in
-- stonks/store/lake.py.
CREATE TABLE filed_fact_versions (
    ticker           VARCHAR   NOT NULL,
    issuer_cik       VARCHAR   NOT NULL,
    line_item        VARCHAR   NOT NULL,
    concept          VARCHAR   NOT NULL,
    unit             VARCHAR   NOT NULL,
    period_start     DATE,
    period_end       DATE      NOT NULL,
    fiscal_year      INTEGER,
    fiscal_period    VARCHAR,
    form             VARCHAR   NOT NULL,
    accession_number VARCHAR   NOT NULL,
    filing_date      DATE      NOT NULL,
    known_at         TIMESTAMP NOT NULL,
    known_at_basis   VARCHAR   NOT NULL,
    value            DOUBLE    NOT NULL,
    source           VARCHAR   NOT NULL,
    natural_key      VARCHAR   NOT NULL UNIQUE
);
CREATE INDEX idx_filed_fact_versions_ticker ON filed_fact_versions (ticker, line_item, period_end);
