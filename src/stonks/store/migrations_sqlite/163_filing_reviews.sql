-- The filing review on a console page (REQ-LEAD-HIST-16).
--
-- filing_reviews: one row per draw. vendor_json is the share of values as
-- first filed that the data vendor now reports otherwise, on the fixed
-- sample of companies, taken when the filings were drawn.
CREATE TABLE filing_reviews (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT    NOT NULL,
    seed        INTEGER NOT NULL,
    companies   INTEGER NOT NULL,
    vendor_json TEXT    NOT NULL
);

-- One figure to read from its filing, as that filing reported it.
CREATE TABLE filing_review_figures (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id        INTEGER NOT NULL REFERENCES filing_reviews(id),
    ticker           TEXT    NOT NULL,
    form             TEXT,
    accession_number TEXT    NOT NULL,
    filing_date      TEXT,
    corrected        INTEGER NOT NULL,
    line_item        TEXT    NOT NULL,
    unit             TEXT    NOT NULL,
    period_start     TEXT,
    period_end       TEXT    NOT NULL,
    value            REAL    NOT NULL,
    later_value      REAL,
    document_url     TEXT    NOT NULL
);
CREATE INDEX idx_filing_review_figures ON filing_review_figures(review_id);

-- What a person read, append only: the newest reading of a figure counts,
-- and an earlier one stays on record. No name is kept here, the audit log
-- has who.
CREATE TABLE filing_review_readings (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    figure_id INTEGER NOT NULL REFERENCES filing_review_figures(id),
    value     REAL    NOT NULL,
    read_at   TEXT    NOT NULL
);
CREATE INDEX idx_filing_review_readings ON filing_review_readings(figure_id);
