-- Yearly figures of EU and UK companies as filed (REQ-LEAD-HIST-14).
--
-- european_fact_versions: one row per version of one figure in a yearly
-- report from the free European filings index. It is apart from
-- filed_fact_versions (the SEC's figures, by CIK and US GAAP element):
-- these are by LEI, in the report's own currency, with IFRS elements.
--
-- days is the length of the period, 0 for a figure at one instant.
-- added_at is when the index added the report (its own time, no zone).
-- known_at is midnight UTC after that day: a decision reads only rows with
-- known_at at or before it. filing_sha256 names the report.
CREATE TABLE european_fact_versions (
    issuer_lei    VARCHAR   NOT NULL,
    line_item     VARCHAR   NOT NULL,
    concept       VARCHAR   NOT NULL,
    unit          VARCHAR   NOT NULL,
    period_start  DATE,
    period_end    DATE      NOT NULL,
    days          INTEGER   NOT NULL,
    report_end    DATE      NOT NULL,
    country       VARCHAR   NOT NULL,
    filing_sha256 VARCHAR   NOT NULL,
    added_at      TIMESTAMP NOT NULL,
    known_at      TIMESTAMP NOT NULL,
    value         DOUBLE    NOT NULL,
    source        VARCHAR   NOT NULL,
    PRIMARY KEY (issuer_lei, concept, unit, period_end, days, filing_sha256)
);
